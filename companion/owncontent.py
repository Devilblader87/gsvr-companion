"""OWN-CONTENT: the player's own extra content for engines the worlds already run. Additive: GET /custom.json.

What it lists (read only, from the player's own install folders; nothing is downloaded, nothing is sent anywhere):
  * GoldSrc custom maps of an owned game (Half-Life, Counter-Strike, ...): maps in <mod>_addon / <mod>_downloads, and maps
    in the base folder that are not on the stock list (STOCK; only games with a full stock list, see stock_kind).
  * GoldSrc mod folders that are not one of the known games (a folder with liblist.gam). A mod is offered when it runs on
    game rules the worlds already have: it names no game DLL, or its game DLL is a byte-identical copy of the installed
    Half-Life / Counter-Strike one (classify_mod). A mod with its own game DLL is listed as not supported, with the reason.
  * Unreal Tournament 2004 custom maps (Maps/*.ut2 whose name is not one of the game's own maps, UT_STOCK; a package id or
    MD5 that the install's System/Packages.md5 lists also counts as stock).
Per map an honest report (bsp_report / ut_report): can it be offered (ok), why not, and which files it names that the
install does not have (missing). Reports are made by a background thread and kept in <cache dir>/owncontent-cache.json
(key = path + size + mtime), so the second start is instant.

Bestandsschutz: /index.json, /status.json, every existing request and every pack stay byte-identical. Maps of known games
are requested exactly as before ('<mod>/<map>', 'models=ut2004.<map>'); their rows here only ADD the custom mark and the
report. Maps of custom mod folders are new requests ('<folder>/<map>'), resolved through State.custom_index (never part of
/index.json); only those go through the offer gate (gate) and the deep pack check (deep_check) in the companion itself.

/custom.json: {"v":1,"rev":n,"pending":n,"groups":[{"game","kind":"maps"|"mod","rules","title","supported","reason",
  "note","maps":[{"name","spec","dir","size","ok","why","modes","missing":[...],"pack"}]}]}
  ok = may be offered; missing = files the map names that the install lacks (the map still loads, with gaps);
  pack = "" (not built / not checked), "ok" or "bad: <reason>" (deep check of the converted pack).
"""
import array, hashlib, json, os, re, struct, threading, time

import cacheguard, csshare, steam

V = 1
CACHE_FILE = "owncontent-cache.json"
CACHE_REV = 1                                    # bump when a report's meaning changes (old cached reports are dropped)
MAX_ENT_LUMP = csshare.MAX_ENT_LUMP
MAX_MIPTEX = 4096
MAX_WAD_LUMPS = 65536
MAX_MISSING = 12                                 # names listed per map (the count is always exact: "missing_n")
MAX_MAPS_PER_GROUP = 2000
CONTENT_SUFFIXES = ("_addon", "", "_downloads")  # tools/gamedirs.py order
CUSTOM_DIR_SUFFIXES = ("_addon", "_downloads")

# ---- stock maps. Only games in STOCK_FULL have a complete list: a base-folder map that is not on it is custom. For the
# other known games a base-folder map counts as stock (put custom maps into <mod>_addon or <mod>_downloads, the folders
# the game itself uses for them). <cache dir>/cs_stock_extra.txt (csshare.load_extra_stock) adds names.
HL_DM = frozenset("""crossfire boot_camp bounce contamination datacore disposal doublecross frenzy gasworks lambda_bunker
pool_party rapidcore rocket_frenzy rustmill snark_pit stalkyard subtransit undertow xen_dm""".split())
HL_CAMPAIGN = re.compile(r"^(c[0-5]a[0-9][a-z0-9]{0,3}|t0a0[a-z0-9]{0,3}|hldemo[0-9])$")      # + the demo maps the Steam install ships (seen on a real install)
STOCK_FULL = ("valve", "cstrike")
RULES_OF = {"valve": "hl", "cstrike": "cs"}      # known game -> rule set name used in /custom.json; others use the mod name
SPAWN_RULES = {"valve": "hl", "cstrike": "cs", "czero": "cs", "gearbox": "hl", "bshift": "hl", "svencoop": "hl", "dmc": "hl", "ricochet": "hl"}
RULE_GAME = {"hl": "valve", "cs": "cstrike"}     # rule set -> the game folder whose DLL defines it
RULE_TITLE = {"hl": "Half-Life", "cs": "Counter-Strike"}
SPAWN_SP, SPAWN_DM, SPAWN_COOP = "info_player_start", "info_player_deathmatch", "info_player_coop"
UT_SPEC = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,39}$")          # ut2004.SPEC_RE's map part
UT_TAG = 0x9E2A83C1
UT_DIRS = (("Textures", (".utx",)), ("StaticMeshes", (".usx",)), ("Maps", (".ut2",)), ("System", (".u",)),
           ("Animations", (".ukx",)), ("Sounds", (".uax",)))  # tools/ut2004_pkg.Install.DIRS
# the maps Unreal Tournament 2004 ships (retail + Editor's Choice / bonus packs, 131 files; names only, checked against a real
# install 2026-12-10). A map with one of these names is stock. System/Packages.md5 of the install lists package ids and
# MD5s of the game's packages but, on that install, only 1 of its 131 maps - so it is only an extra signal, not the rule.
UT_STOCK = frozenset("""as-bp2-acatana as-bp2-jumpship as-bp2-outback as-bp2-subrosa as-bp2-thrust as-convoy as-fallencity as-glacier
as-junkyard as-mothership as-robotfactory br-anubis br-bifrost br-bridgeoffate br-canyon br-colossus br-de-elecfields br-disclosure
br-icefields br-serenity br-skyline br-slaughterhouse br-twintombs ctf-1on1-joust ctf-absolutezero ctf-avaris ctf-bp2-concentrate
ctf-bp2-pistola ctf-bridgeoffate ctf-chrome ctf-citadel ctf-colossus ctf-de-elecfields ctf-december ctf-doubledammage ctf-face3
ctf-faceclassic ctf-geothermal ctf-grassyknoll ctf-grendelkeep ctf-january ctf-lostfaith ctf-magma ctf-maul ctf-moondragon
ctf-orbital2 ctf-smote ctf-twintombs dm-1on1-albatross dm-1on1-crash dm-1on1-desolation dm-1on1-idoma dm-1on1-irondust
dm-1on1-mixer dm-1on1-roughinery dm-1on1-serpentine dm-1on1-spirit dm-1on1-squader dm-1on1-trite dm-antalus dm-asbestos
dm-bp2-calandras dm-bp2-goopgod dm-compressed dm-corrugation dm-curse4 dm-de-grendelkeep dm-de-ironic dm-de-osiris2 dm-deck17
dm-desertisle dm-flux2 dm-gael dm-gestalt dm-goliath dm-hyperblast2 dm-icetomb dm-inferno dm-injector dm-insidious dm-irondeity
dm-junkyard dm-leviathan dm-metallurgy dm-morpheus3 dm-oceanic dm-phobos2 dm-plunge dm-rankin dm-rrajigar dm-rustatorium
dm-sulphur dm-tokaraforest dm-trainingday dom-access dom-aswan dom-atlantis dom-conduit dom-core dom-junkyard dom-outrigger
dom-renascent dom-ruination dom-scorchedearth dom-sepukkugorge dom-suntemple endgame entry mov-ut2-intro mov-ut2004-intro nointro
nvidialogo ons-adara ons-arcticstronghold ons-crossfire ons-dawn ons-dria ons-frostbite ons-islandhop ons-primeval ons-redplanet
ons-severance ons-torlan ons-tricky ons-urban particleexamples tut-br tut-ctf tut-dm tut-dom2 tut-ons""".split())
UT_GUARD_MIN = 20                                              # installs with fewer maps are not judged by the fail-safe (custom_json)
UT_SUPPORTED_PREFIX = "dm-"                                    # ut2004.map_names: the world plays deathmatch maps
UT_TYPES = {"ctf": "Capture the Flag", "br": "Bombing Run", "dom": "Double Domination", "ons": "Onslaught", "as": "Assault",
            "vctf": "Vehicle CTF", "tdm": "Team Deathmatch"}


def is_stock(mod, name, extra=frozenset()):
    """True = ships with the game (by name). Only meaningful for STOCK_FULL games."""
    n = name.lower()
    if n in extra:
        return True
    if mod == "cstrike":
        return n in csshare.CLASSIC
    if mod == "valve":
        return n in HL_DM or bool(HL_CAMPAIGN.match(n))
    return True


def stock_kind(mod, name, folder, extra=frozenset()):
    """-> "custom" | "stock". folder = the content folder the map was found in (e.g. cstrike_downloads)."""
    if is_stock(mod, name, extra) and mod in STOCK_FULL:
        return "stock"                           # a stock map is stock wherever it lies (csshare rule)
    if folder.lower().endswith(CUSTOM_DIR_SUFFIXES):
        return "custom"
    return "custom" if mod in STOCK_FULL else "stock"


# ------------------------------------------------------------------------------------------ files (case-insensitive)
class _Dirs:
    """case-insensitive lookups below a few folders (GoldSrc content is written for Windows); listings are cached"""

    def __init__(self):
        self._ls = {}

    def ls(self, d):
        if d not in self._ls:
            try:
                self._ls[d] = {n.lower(): n for n in os.listdir(d)}
            except OSError:
                self._ls[d] = {}
        return self._ls[d]

    def find(self, dirs, rel):
        """first folder of dirs holding rel ('sound/x/y.wav', lower case) -> abs path or None"""
        for d in dirs:
            p = d
            for seg in rel.split("/"):
                n = self.ls(p).get(seg.lower())
                if n is None:
                    p = None
                    break
                p = os.path.join(p, n)
            if p and os.path.isfile(p):
                return p
        return None


def content_dirs(game_root, mod, fallback="valve"):
    """existing content folders in the converter's search order (tools/gamedirs.content_dirs), any letter case"""
    try:
        have = {n.lower(): n for n in os.listdir(game_root)}
    except OSError:
        return []
    names = [mod + s for s in CONTENT_SUFFIXES]
    if fallback and fallback not in names:
        names.append(fallback)
    out = []
    for n in names:
        if n.lower() in have:
            p = os.path.join(game_root, have[n.lower()])
            if os.path.isdir(p) and p not in out:
                out.append(p)
    return out


# ------------------------------------------------------------------------------------------ liblist.gam / mods
def parse_liblist(text):
    """liblist.gam -> {key: value} (keys lower case; 'key "value"' or 'key value' lines, // comments)"""
    out = {}
    for line in text.splitlines()[:200]:
        line = line.split("//", 1)[0].strip()
        if not line:
            continue
        m = re.match(r'^([A-Za-z_][A-Za-z0-9_]{0,31})\s+(?:"([^"]{0,200})"|(\S{1,200}))', line)
        if m and m.group(1).lower() not in out:
            out[m.group(1).lower()] = (m.group(2) if m.group(2) is not None else m.group(3)).strip()
    return out


def _sha(path, limit=64 << 20):
    try:
        if os.path.getsize(path) > limit:
            return None
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 20), b""):
                h.update(blk)
        return h.hexdigest()
    except OSError:
        return None


def _rel_ok(rel):
    segs = rel.split("/")
    return 0 < len(segs) <= 4 and all(csshare.SEG.match(s) and ".." not in s for s in segs)


def _game_dlls(dirs, game_root, folder):
    """every file below <folder>/dlls and <folder>/cl_dlls -> {'dlls/hl.dll': path} (lower-case keys)"""
    out = {}
    root = os.path.join(game_root, dirs.ls(game_root).get(folder.lower(), folder))
    for sub in ("dlls", "cl_dlls"):
        d = os.path.join(root, dirs.ls(root).get(sub, sub))
        for low, n in dirs.ls(d).items():
            if low.endswith((".dll", ".so", ".dylib")):
                out[sub + "/" + low] = os.path.join(d, n)
    return out


def classify_mod(game_root, folder, allowed=frozenset(("valve", "cstrike")), dirs=None):
    """A mod folder (liblist.gam, not a known game) -> {"title","rules","supported","reason","note","mode"}.
    supported = it runs on rules the worlds have: no game DLL of its own, or one that is byte-identical to the installed
    Half-Life / Counter-Strike DLL. allowed = the known games the companion may serve (ownership)."""
    dirs = dirs or _Dirs()
    root = os.path.join(game_root, dirs.ls(game_root).get(folder.lower(), folder))
    res = {"title": folder, "rules": "", "supported": False, "reason": "", "note": "", "mode": "any"}
    ll_name = dirs.ls(root).get("liblist.gam")
    try:
        with open(os.path.join(root, ll_name or "liblist.gam"), "rb") as fh:
            ll = parse_liblist(fh.read(16384).decode("latin-1"))
    except OSError:
        res["reason"] = "liblist.gam not readable"
        return res
    title = re.sub(r"[^\x20-\x7e]", "", ll.get("game", "")).strip()[:48]
    res["title"] = title or folder
    res["mode"] = {"singleplayer_only": "sp", "multiplayer_only": "mp"}.get(ll.get("type", "").lower(), "any")
    named = []
    for k in ("gamedll", "gamedll_linux", "gamedll_osx"):
        v = ll.get(k, "").replace("\\", "/").strip().lstrip("/").lower()
        if v and v not in named:
            named.append(v)
    fb = ll.get("fallback_dir", "").strip().lower()
    mine = _game_dlls(dirs, game_root, folder)
    refs = {r: _game_dlls(dirs, game_root, g) for r, g in RULE_GAME.items()}
    rules = ""
    if not named:
        rules = "cs" if fb == "cstrike" else "hl"
        res["reason"] = "no game DLL of its own: runs on %s rules" % RULE_TITLE[rules]
    else:
        present = [n for n in named if _rel_ok(n) and n in mine]
        if not present:
            res["reason"] = "liblist.gam names a game DLL (%s) that is not in the folder: cannot tell which rules it needs" % named[0][:60]
            return res
        same = {}
        for n in present:
            h = _sha(mine[n])
            for r, files in refs.items():
                if h and any(_sha(p) == h for k, p in files.items() if k.startswith("dlls/")):
                    same[n] = r
        if len(same) == len(present) and len(set(same.values())) == 1:
            rules = next(iter(same.values()))
            res["reason"] = "its game DLL is a copy of the installed %s one: runs on %s rules" % (RULE_TITLE[rules], RULE_TITLE[rules])
        else:
            res["reason"] = "own game DLL (%s): its rules are not ported yet" % present[0][:60]
            return res
    if RULE_GAME[rules] not in allowed:
        res["rules"] = rules
        res["reason"] = "needs %s, which was not found or is not allowed" % RULE_TITLE[rules]
        return res
    res["rules"], res["supported"] = rules, True
    own_cl = [p for n, p in mine.items() if n.startswith("cl_dlls/")]
    ref_cl = {_sha(p) for n, p in refs[rules].items() if n.startswith("cl_dlls/")}
    if own_cl and any(_sha(p) not in ref_cl for p in own_cl):
        res["note"] = "own client DLL: HUD and effects follow %s" % RULE_TITLE[rules]
    return res


def custom_mod_folders(game_root):
    """mod folders of a GoldSrc root that are not one of the known games (liblist.gam + safe name), lower case"""
    try:
        return [m for m in steam.mods_in_root(game_root) if m not in steam.MOD_TO_APP]
    except OSError:
        return []


# ------------------------------------------------------------------------------------------ GoldSrc map report
def _wad_names(path, cache):
    """lump names (lower case) of a WAD2/WAD3 file; cached by (path, size, mtime)"""
    try:
        st = os.stat(path)
    except OSError:
        return frozenset()
    key = (path, st.st_size, int(st.st_mtime))
    if key in cache:
        return cache[key]
    names = set()
    try:
        with open(path, "rb") as fh:
            head = fh.read(12)
            if len(head) == 12 and head[:4] in (b"WAD3", b"WAD2"):
                n, off = struct.unpack_from("<ii", head, 4)
                if 0 <= n <= MAX_WAD_LUMPS and 12 <= off and off + 32 * n <= st.st_size:
                    fh.seek(off)
                    d = fh.read(32 * n)
                    for i in range(len(d) // 32):
                        names.add(d[32 * i + 16:32 * i + 32].split(b"\0", 1)[0].decode("latin-1").lower())
    except OSError:
        pass
    cache[key] = frozenset(names)
    return cache[key]


def _read_at(fh, off, ln):
    fh.seek(off)
    return fh.read(ln)


def bsp_read(path):
    """Bounded read of a GoldSrc BSP v30: -> (entity dicts, external texture names). Raises ValueError with the reason.
    Reads the header, the entity lump (<= 1 MiB) and the miptex headers only."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(csshare.BSP_HEADER)
            if len(head) < csshare.BSP_HEADER:
                raise ValueError("not a map file (too small)")
            ver = struct.unpack_from("<i", head, 0)[0]
            if ver != csshare.BSP_VERSION:
                raise ValueError("not a GoldSrc map (BSP version %d, the engine reads 30)" % ver)
            lumps = [struct.unpack_from("<ii", head, 4 + 8 * i) for i in range(csshare.BSP_LUMPS)]
            for off, ln in lumps:
                if off < 0 or ln < 0 or off + ln > size:
                    raise ValueError("damaged map file (a lump lies outside the file)")

            def looks(i):                         # csshare._looks_like_entities on the first bytes
                off, ln = lumps[i]
                h = _read_at(fh, off, min(ln, 8)) if ln > 0 else b""
                return h.lstrip()[:1] == b"{" and all(c in (9, 10, 13, 0) or 32 <= c < 127 for c in h)
            if not looks(0) and looks(1):         # Blue Shift order
                lumps[0], lumps[1] = lumps[1], lumps[0]
            off, ln = lumps[0]
            if ln > MAX_ENT_LUMP:
                raise ValueError("entity list too large (%d bytes)" % ln)
            ents = csshare.parse_entities(_read_at(fh, off, ln).split(b"\0", 1)[0].decode("latin-1"))
            ext = []
            off, ln = lumps[2]
            if ln >= 4:
                n = struct.unpack("<i", _read_at(fh, off, 4))[0]
                if not 0 <= n <= MAX_MIPTEX or 4 + 4 * n > ln:
                    raise ValueError("damaged map file (texture list)")
                offs = struct.unpack("<%di" % n, _read_at(fh, off + 4, 4 * n)) if n else ()
                for o in offs:
                    if o < 0:
                        continue                  # unused slot
                    if o + 40 > ln:
                        raise ValueError("damaged map file (texture entry)")
                    mt = _read_at(fh, off + o, 40)
                    if struct.unpack_from("<I", mt, 24)[0] == 0:      # no pixel data in the map: comes from a WAD
                        nm = mt[:16].split(b"\0", 1)[0].decode("latin-1").lower()
                        if nm and nm not in ext:
                            ext.append(nm)
    except OSError as e:
        raise ValueError("map file not readable (%s)" % e.__class__.__name__)
    except struct.error:
        raise ValueError("damaged map file")
    return ents, ext


def _refs(ents):
    """entity keys -> (wads, sky, [rel paths of models / sprites / sounds]) with csshare's rules"""
    wads, sky, rels = [], "", []
    for e in ents:
        if e.get("classname", "").lower() == "worldspawn":
            for w in e.get("wad", "").replace("\\", "/").split(";"):
                b = w.strip().split("/")[-1].lower()
                if b.endswith(".wad") and csshare.SEG.match(b) and ".." not in b and b not in wads and len(wads) < 64:
                    wads.append(b)
            sk = e.get("skyname", "").strip()
            if csshare.SKY_NAME.match(sk) and not sky:
                sky = sk.lower()
        for keys, prefix, exts in ((csshare.MODEL_KEYS, "models", (".mdl",)), (csshare.SPRITE_KEYS, "sprites", (".spr",)),
                                   (csshare.SOUND_KEYS, "sound", (".wav",))):
            for k in keys:
                r = csshare.norm_ref(e.get(k, ""), prefix, exts)
                if r and r not in rels and len(rels) < 3 * csshare.MAX_REFS:
                    rels.append(r)
    return wads, sky, rels


def bsp_report(path, game_root, mod, rules="hl", dirs=None, wad_cache=None):
    """The honest report of one GoldSrc map: {"ok","why","modes","missing","missing_n","ents"}.
    ok False = must not be offered (unreadable / damaged file, no entities, no spawn point for the rules).
    missing = files / textures the map names that no content folder (<mod>_addon, <mod>, <mod>_downloads, valve) has."""
    dirs = dirs or _Dirs()
    wad_cache = {} if wad_cache is None else wad_cache
    rep = {"ok": False, "why": "", "modes": [], "missing": [], "missing_n": 0, "ents": 0}
    try:
        ents, ext = bsp_read(path)
    except ValueError as e:
        rep["why"] = str(e)
        return rep
    rep["ents"] = len(ents)
    if not ents:
        rep["why"] = "the map has no entities"
        return rep
    cls = {}
    for e in ents:
        c = e.get("classname", "").lower()
        cls[c] = cls.get(c, 0) + 1
    if rules == "cs":
        if cls.get(SPAWN_SP) and cls.get(SPAWN_DM):
            rep["modes"] = ["cs"]
        else:
            rep["why"] = "no spawn points for both teams"
            return rep
    elif rules == "any":                          # a known game whose spawn classes are not judged here (team spawns differ)
        if any(k.startswith("info_player_") for k in cls):
            rep["modes"] = ["any"]
        else:
            rep["why"] = "no player spawn point"
            return rep
    else:
        if cls.get(SPAWN_SP):
            rep["modes"].append("sp")
        if cls.get(SPAWN_DM):
            rep["modes"].append("dm")
        if cls.get(SPAWN_COOP):
            rep["modes"].append("coop")
        if not rep["modes"]:
            rep["why"] = "no player spawn point"
            return rep
    cd = content_dirs(game_root, mod)
    wads, sky, rels = _refs(ents)
    miss = []
    for w in wads:
        if not dirs.find(cd, w):
            miss.append("wad " + w)
    if ext:
        have = set()
        for d in cd:
            for low, n in dirs.ls(d).items():
                if low.endswith(".wad"):
                    have |= _wad_names(os.path.join(d, n), wad_cache)
        for t in ext:
            if t not in have:
                miss.append("texture " + t)
    if sky and not all(dirs.find(cd, "gfx/env/%s%s.tga" % (sky, s)) or dirs.find(cd, "gfx/env/%s%s.bmp" % (sky, s)) for s in csshare.SKY_SIDES):
        miss.append("sky " + sky)
    for r in rels:
        if not dirs.find(cd, r):
            miss.append(r)
    rep["ok"] = True
    rep["missing_n"] = len(miss)
    rep["missing"] = miss[:MAX_MISSING]
    return rep


# ------------------------------------------------------------------------------------------ UT2004
class _R:
    def __init__(self, b, o=0):
        self.b, self.o = b, o

    def take(self, n):
        if n < 0 or self.o + n > len(self.b):
            raise ValueError("package truncated")
        r = self.b[self.o:self.o + n]
        self.o += n
        return r

    def u32(self):
        return struct.unpack("<I", self.take(4))[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def cidx(self):
        b = self.take(1)[0]
        neg, v, more, sh = b & 0x80, b & 0x3f, b & 0x40, 6
        while more:
            c = self.take(1)[0]
            v |= (c & 0x7f) << sh
            sh += 7
            more = c & 0x80
            if sh > 34:
                raise ValueError("bad compact index")
        return -v if neg else v

    def name(self):
        n = self.cidx()
        if n < 0:
            return self.take(-n * 2).decode("utf-16-le", "replace").rstrip("\0")
        return self.take(n).decode("latin-1").rstrip("\0")


def ut_package(path, max_bytes=512 << 20):
    """UE2 package header -> {"ver","guid","imports":[top-level package names],"classes":{export class name: count}}.
    Reads the name, import and export tables only. Raises ValueError."""
    try:
        size = os.path.getsize(path)
        if size > max_bytes:
            raise ValueError("file too large")
        with open(path, "rb") as fh:
            head = fh.read(64)
            r = _R(head)
            if len(head) < 36 or r.u32() != UT_TAG:
                raise ValueError("not an Unreal package")
            ver = struct.unpack("<HH", r.take(4))[0]
            r.u32()
            nc, no, ec, eo, ic, io = [r.u32() for _ in range(6)]
            guid = head[36:52].hex() if ver >= 68 and len(head) >= 52 else ""
            if max(nc, ec, ic) > 1 << 20 or max(no, eo, io) > size:
                raise ValueError("package tables out of range")
            order = sorted([(no, "n"), (io, "i"), (eo, "e")])
            ends = {k: (order[i + 1][0] if i + 1 < len(order) else size) for i, (_o, k) in enumerate(order)}
            tabs = {}
            for off, k in order:                 # each table: from its offset to the next table (bounded 64 MiB)
                ln = max(0, min(ends[k] if ends[k] > off else size, off + (64 << 20)) - off)
                tabs[k] = _R(_read_at(fh, off, ln))
        names = []
        r = tabs["n"]
        for _ in range(nc):
            names.append(r.name())
            r.u32()

        def nm(i):
            if not 0 <= i < len(names):
                raise ValueError("name index out of range")
            return names[i]
        imports, r = [], tabs["i"]
        for _ in range(ic):
            r.cidx()
            cn = nm(r.cidx())
            pk = r.i32()
            on = nm(r.cidx())
            imports.append((cn, pk, on))
        classes, r = {}, tabs["e"]
        for _ in range(ec):
            cl = r.cidx()
            r.cidx()
            r.i32()
            r.cidx()
            r.u32()
            sz = r.cidx()
            if sz > 0:
                r.cidx()
            if cl < 0 and -cl - 1 < len(imports):
                c = imports[-cl - 1][2]
                classes[c] = classes.get(c, 0) + 1
    except OSError as e:
        raise ValueError("file not readable (%s)" % e.__class__.__name__)
    except (struct.error, IndexError):
        raise ValueError("damaged package")
    tops = []
    for cn, pk, on in imports:
        if pk == 0 and cn.lower() == "package" and on.lower() not in tops:
            tops.append(on.lower())
    return {"ver": ver, "guid": guid, "imports": tops, "classes": classes}


def ut_install_packages(root):
    """package name (lower case) -> True for every package file the converter can open (tools/ut2004_pkg.Install)"""
    out = set()
    for d, exts in UT_DIRS:
        try:
            names = os.listdir(os.path.join(root, d))
        except OSError:
            continue
        for f in names:
            b, e = os.path.splitext(f)
            if e.lower() in (".utx", ".usx", ".ut2", ".u", ".ukx", ".uax"):
                out.add(b.lower())
    return out


def ut_stock(root):
    """System/Packages.md5 of the player's own install -> (file names, hex tokens) it lists, lower case; (None, None) when
    the file is missing / empty (then no map can be called custom: nothing is guessed)."""
    try:
        sysd = os.path.join(root, "System")
        fn = {n.lower(): n for n in os.listdir(sysd)}.get("packages.md5")
        if not fn:
            return None, None
        with open(os.path.join(sysd, fn), "rb") as fh:
            text = fh.read(8 << 20).decode("latin-1")
    except OSError:
        return None, None
    files = {m.lower() for m in re.findall(r"[A-Za-z0-9_\-\[\]\(\)\.]+\.(?:ut2|utx|usx|uax|ukx|u)\b", text, re.I)}
    hexes = {m.lower() for m in re.findall(r"\b[0-9A-Fa-f]{32}\b", text)}
    if not files and not hexes:
        return None, None
    return files, hexes


def ut_is_stock(file_name, guid, stock):
    files, hexes = stock
    if file_name.lower() in files:
        return True
    if guid:
        raw = bytes.fromhex(guid)
        a, b, c, d = struct.unpack("<4I", raw)
        forms = {guid, "%08x%08x%08x%08x" % (a, b, c, d)}
        return bool(forms & hexes)
    return False


def ut_report(path, have):
    """The honest report of one UT2004 map: ok False = must not be offered; missing = packages it imports that the install lacks."""
    rep = {"ok": False, "why": "", "modes": [], "missing": [], "missing_n": 0, "ents": 0}
    try:
        p = ut_package(path)
    except ValueError as e:
        rep["why"] = str(e)
        return rep
    rep["ents"] = sum(p["classes"].values())
    if not p["classes"].get("PlayerStart"):
        rep["why"] = "no player start in the map"
        return rep
    miss = ["package " + n for n in p["imports"] if n not in have]
    rep["ok"], rep["modes"] = True, ["dm"]
    rep["missing_n"], rep["missing"] = len(miss), miss[:MAX_MISSING]
    return rep


def _md5(path, limit=512 << 20):
    try:
        if os.path.getsize(path) > limit:
            return None
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for blk in iter(lambda: fh.read(1 << 20), b""):
                h.update(blk)
        return h.hexdigest()
    except OSError:
        return None


def ut_job_report(path, have, hexes, preset=""):
    """Background report of one UT2004 map that is not stock by file name / package GUID: a file whose MD5 the install's
    Packages.md5 lists is stock after all ({"stock": True}: the row is hidden); else the preset reason (unsupported game
    type, name) or the full ut_report."""
    md = _md5(path)
    if md and hexes and md in hexes:
        return {"stock": True, "ok": False, "why": "stock map", "modes": [], "missing": [], "missing_n": 0, "ents": 0}
    if preset:
        return {"ok": False, "why": preset, "modes": [], "missing": [], "missing_n": 0, "ents": 0}
    return ut_report(path, have)


def ut_maps(root):
    """Maps/*.ut2 -> [(name lower, file name, path, size)]"""
    out = []
    md = os.path.join(root, "Maps")
    try:
        names = sorted(os.listdir(md))
    except OSError:
        return out
    for f in names:
        b, e = os.path.splitext(f)
        if e.lower() == ".ut2":
            p = os.path.join(md, f)
            try:
                out.append((b.lower(), f, p, os.path.getsize(p)))
            except OSError:
                pass
    return out


# ------------------------------------------------------------------------------------------ deep pack check
def deep_check(path, max_bytes=256 << 20):
    """Deep check of a converted GoldSrc pack (GSV2 / GSV3) beyond builder.validate_pack: every vertex value finite and
    within +-1e6, every index inside the vertex count. -> "" (fine) or the reason. Other pack kinds are not judged ("")."""
    try:
        size = cacheguard.size(path)
        with cacheguard.open_cache(path, "rb") as fh:      # the cache may be an encrypted envelope (opt-in)
            head = fh.read(64)
            if head[:4] not in (b"GSV2", b"GSV3") or len(head) < 64:
                return ""
            hdr, v, i = struct.unpack_from("<3i", head, 4)
            if hdr < 64 or v <= 0 or i <= 0 or i % 3 or hdr + (v * 11 + i) * 4 > size or (v * 11 + i) * 4 > max_bytes:
                return "pack header out of range"
            fh.seek(hdr)
            vf = array.array("f")
            vf.frombytes(fh.read(v * 11 * 4))
            ix = array.array("i")
            ix.frombytes(fh.read(i * 4))
    except (OSError, struct.error) as e:
        return "pack not readable (%s)" % e.__class__.__name__
    if struct.pack("=H", 1)[0] != 1:
        vf.byteswap()
        ix.byteswap()
    lo, hi = min(vf), max(vf)
    if not (lo == lo and hi == hi) or lo < -1e6 or hi > 1e6:          # NaN compares unequal to itself
        return "pack has non-finite or absurd vertex values"
    tot = sum(vf)                                                       # a NaN can hide from min / max, not from a sum
    if tot != tot:
        return "pack has non-finite vertex values"
    if min(ix) < 0 or max(ix) >= v:
        return "pack has triangle indices outside the vertex list"
    return ""


# ------------------------------------------------------------------------------------------ scan
class Content:
    """One scan result: groups for /custom.json + the index of custom mod folders (State.custom_index)."""

    def __init__(self):
        self.groups = []          # [{"game","kind","rules","title","supported","reason","note","maps":[row]}]
        self.custom_index = {}    # folder -> {"appid":0,"name","game_root","maps":{name:{"path","size","dir"}},"rules"}
        self.jobs = []            # [(group index, row index, kind, path, game_root, mod, rules)]
        self.ut_hexes = {}        # UT2004 install root -> hex tokens of its System/Packages.md5 (stock package ids / md5s)


def _row(name, spec, folder, size):
    return {"name": name, "spec": spec, "dir": folder, "size": size, "ok": False, "why": "not checked yet", "modes": [],
            "missing": [], "missing_n": 0, "pack": ""}


def scan(ownership, index, extra_stock=frozenset(), log=None):
    """ownership / index = State.ownership / State.index (read only). -> Content. Cheap: directory listings, liblist.gam
    and DLL hashes of mod folders; the per-map reports are made later (Scanner)."""
    c = Content()
    dirs = _Dirs()
    allowed = {m for m, e in ownership.items() if e.get("allowed") and m in steam.MOD_TO_APP}
    roots = []
    for mod in sorted(allowed):
        e = index.get(mod) or {}
        maps = e.get("maps") or {}
        root = e.get("game_root")
        if not root:
            continue
        if root not in roots:
            roots.append(root)
        rows = []
        for name in sorted(maps):
            m = maps[name]
            if not isinstance(m, dict) or not m.get("path") or stock_kind(mod, name, str(m.get("dir", "")), extra_stock) != "custom":
                continue
            if len(rows) >= MAX_MAPS_PER_GROUP:
                break
            rows.append(_row(name, mod + "/" + name, str(m.get("dir", "")), int(m.get("size", 0) or 0)))
            c.jobs.append((len(c.groups), len(rows) - 1, "bsp", m["path"], root, mod, SPAWN_RULES.get(mod, "any")))
        if rows:
            c.groups.append({"game": mod, "kind": "maps", "rules": RULES_OF.get(mod, mod), "title": str(e.get("name", mod)),
                             "supported": True, "reason": "", "note": "", "maps": rows})
    for root in roots:
        for folder in custom_mod_folders(root):
            if folder in c.custom_index or any(g["game"] == folder for g in c.groups):
                continue
            try:
                info = classify_mod(root, folder, allowed, dirs)
            except Exception as ex:                      # noqa: BLE001 - one odd folder never stops the scan
                info = {"title": folder, "rules": "", "supported": False, "reason": "folder not readable (%s)" % ex.__class__.__name__, "note": "", "mode": "any"}
            g = {"game": folder, "kind": "mod", "rules": info["rules"], "title": info["title"], "supported": info["supported"],
                 "reason": info["reason"], "note": info["note"], "mode": info["mode"], "maps": []}
            if info["supported"]:
                sub = steam.build_index({folder: {"allowed": True, "appid": 0, "name": info["title"], "game_root": root}}).get(folder, {})
                maps = sub.get("maps") or {}
                for name in sorted(maps)[:MAX_MAPS_PER_GROUP]:
                    m = maps[name]
                    g["maps"].append(_row(name, folder + "/" + name, m["dir"], m["size"]))
                    c.jobs.append((len(c.groups), len(g["maps"]) - 1, "bsp", m["path"], root, folder, info["rules"]))
                c.custom_index[folder] = {"appid": 0, "name": info["title"], "game_root": root, "maps": maps, "rules": info["rules"]}
            c.groups.append(g)
    ue = ownership.get("ut2004") or {}
    if ue.get("allowed") and ue.get("game_root"):
        _scan_ut(c, ue["game_root"])
    if log:
        n = sum(len(g["maps"]) for g in c.groups)
        if c.groups:
            log("own content: %d custom map(s) in %d group(s); %d mod folder(s) not supported yet" % (
                n, len(c.groups), sum(1 for g in c.groups if g["kind"] == "mod" and not g["supported"])))
    return c


def _scan_ut(c, root):
    stock = ut_stock(root)
    g = {"game": "ut2004", "kind": "maps", "rules": "ut2004-dm", "title": "Unreal Tournament 2004", "supported": True, "reason": "",
         "note": "", "maps": []}
    has_list = stock[0] is not None                # System/Packages.md5 readable: its ids / MD5s are an extra stock signal
    g["ut_total"] = 0
    c.ut_hexes[root] = stock[1] if has_list else None
    for name, fn, path, size in ut_maps(root):
        g["ut_total"] += 1
        if name in UT_STOCK:
            continue
        guid = ""
        if has_list and fn.lower() not in stock[0]:
            try:
                with open(path, "rb") as fh:
                    h = fh.read(52)
                guid = h[36:52].hex() if len(h) >= 52 and struct.unpack_from("<I", h, 0)[0] == UT_TAG else ""
            except OSError:
                guid = ""
        if (has_list and ut_is_stock(fn, guid, stock)) or len(g["maps"]) >= MAX_MAPS_PER_GROUP:
            continue
        row = _row(name, "ut2004." + name, "Maps", size)
        g["maps"].append(row)
        kind = name.split("-", 1)[0]
        preset = ""                              # a reason known from the name alone
        if not name.startswith(UT_SUPPORTED_PREFIX):
            preset = "game type not supported yet (%s)" % UT_TYPES.get(kind, kind.upper()[:8])
        elif not UT_SPEC.match(name):
            preset = "map file name cannot be requested (letters, digits, - and _ only, at most 40)"
        # every row gets a job: the background check also hashes the file, a file whose MD5 the install lists is stock after all
        c.jobs.append((len(c.groups), len(g["maps"]) - 1, "ut", path, root, "ut2004", "!" + preset if preset else "ut2004-dm"))
    if g["maps"]:
        c.groups.append(g)


# ------------------------------------------------------------------------------------------ background reports + cache
def _stat_key(path):
    try:
        st = os.stat(path)
        return "%s|%d|%d" % (path, st.st_size, int(st.st_mtime))
    except OSError:
        return None


class Scanner:
    """Holds the current Content, fills in the per-map reports in a background thread (one map at a time, a short sleep in
    between: never competes with a live conversion) and answers /custom.json."""

    def __init__(self, cache_dir=None, log=print, pause=0.02):
        self.cache_dir, self.log, self.pause = cache_dir, log, pause
        self.lock = threading.RLock()
        self.content = Content()
        self.rev = 0
        self.pending = 0
        self._gen = 0
        self._cache = self._load()
        self._thread = None

    # -- persistent report cache
    def _path(self):
        return os.path.join(self.cache_dir, CACHE_FILE) if self.cache_dir else None

    def _load(self):
        p = self._path()
        try:
            with open(p, encoding="utf-8") as fh:
                j = json.load(fh)
            if isinstance(j, dict) and j.get("rev") == CACHE_REV and isinstance(j.get("reports"), dict):
                return {k: v for k, v in j["reports"].items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            pass
        return {}

    def _save(self):
        p = self._path()
        if not p:
            return
        try:
            with self.lock:
                data = json.dumps({"rev": CACHE_REV, "reports": self._cache}, separators=(",", ":"))
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(data)
            os.replace(tmp, p)
        except OSError:
            pass

    # -- scan
    def set_content(self, content, background=True):
        with self.lock:
            self.content = content
            self._gen += 1
            gen = self._gen
            self.rev += 1
            self.pending = len(content.jobs)
        if background:
            t = threading.Thread(target=self._run, args=(gen,), name="owncontent", daemon=True)
            self._thread = t
            t.start()
        else:
            self._run(gen)

    def _run(self, gen):
        dirs, wads, have_ut, dirty, live = _Dirs(), {}, {}, False, set()
        with self.lock:
            jobs = list(self.content.jobs)
            groups = self.content.groups
            ut_hexes = dict(self.content.ut_hexes)
        for gi, ri, kind, path, root, mod, rules in jobs:
            with self.lock:
                if gen != self._gen:
                    return
            key = _stat_key(path)
            ck = "%s|%s|%s" % (kind, rules, key) if key else None
            if ck:
                live.add(ck)
            rep = self._cache.get(ck) if ck else None
            if rep is None:
                try:
                    if kind == "ut":
                        if root not in have_ut:
                            have_ut[root] = ut_install_packages(root)
                        rep = ut_job_report(path, have_ut[root], ut_hexes.get(root), rules[1:] if rules.startswith("!") else "")
                    else:
                        rep = bsp_report(path, root, mod, rules, dirs, wads)
                except Exception as ex:                  # noqa: BLE001 - a report never takes the companion down
                    rep = {"ok": False, "why": "check failed (%s)" % ex.__class__.__name__, "modes": [], "missing": [], "missing_n": 0, "ents": 0}
                if ck:
                    with self.lock:
                        self._cache[ck] = rep
                    dirty = True
                if self.pause:
                    time.sleep(self.pause)
            with self.lock:
                if gen != self._gen:
                    return
                row = groups[gi]["maps"][ri]
                row.update(ok=bool(rep.get("ok")), why=str(rep.get("why", "")), modes=list(rep.get("modes", [])),
                           missing=list(rep.get("missing", [])), missing_n=int(rep.get("missing_n", 0)))
                if rep.get("stock"):
                    row["stock"] = True
                self.pending -= 1
                if self.pending % 25 == 0:
                    self.rev += 1
        with self.lock:
            self.rev += 1
            if len(self._cache) > 4 * max(64, len(live)):           # forget reports of files that are gone
                self._cache = {k: v for k, v in self._cache.items() if k in live}
                dirty = True
        if dirty:
            self._save()

    def wait(self, timeout=30.0):
        t = self._thread
        if t is not None:
            t.join(timeout)
        return self.pending == 0

    # -- answers
    def custom_index(self):
        with self.lock:
            return self.content.custom_index

    def row(self, spec):
        s = (spec or "").lower()
        with self.lock:
            for g in self.content.groups:
                for r in g["maps"]:
                    if r["spec"] == s and not r.get("stock"):
                        return g, r
        return None, None

    def gate(self, mod, name):
        """Offer gate for a map of a CUSTOM MOD FOLDER (new request kind): raises RuntimeError with the reason when the map
        must not be built. Maps of known games never come here (their requests behave as before)."""
        g, r = self.row(mod + "/" + name)
        if r is None:
            return
        if not g.get("supported", True):
            raise RuntimeError("mod '%s' not supported yet: %s" % (mod, g.get("reason", "")))
        if r["why"] == "not checked yet":
            ci = self.custom_index().get(mod) or {}
            m = (ci.get("maps") or {}).get(name)
            if m:
                rep = bsp_report(m["path"], ci["game_root"], mod, ci.get("rules", "hl"))
                with self.lock:
                    r.update(ok=rep["ok"], why=rep["why"], modes=rep["modes"], missing=rep["missing"], missing_n=rep["missing_n"])
                    self.rev += 1
        if not r["ok"]:
            raise RuntimeError("map '%s/%s' cannot be offered: %s" % (mod, name, r["why"]))

    def note_pack(self, spec, path, enforce=False):
        """After a build: deep check of the pack, remembered in the map's row ("pack"). enforce (custom mod folders only)
        raises RuntimeError on a bad pack so it is never served."""
        g, r = self.row(spec)
        if r is None:
            return ""
        try:
            why = deep_check(path)
        except Exception as ex:                          # noqa: BLE001
            why = "pack check failed (%s)" % ex.__class__.__name__
        with self.lock:
            r["pack"] = "bad: " + why if why else "ok"
            self.rev += 1
        if why and enforce:
            raise RuntimeError("map '%s' failed the pack check: %s" % (spec, why))
        return why

    def custom_json(self):
        with self.lock:
            groups = []
            for g in self.content.groups:
                rows = [{k: v for k, v in r.items() if k != "stock"} for r in g["maps"] if not r.get("stock")]
                note = g["note"]
                total = g.get("ut_total", 0)
                if total >= UT_GUARD_MIN and len(rows) * 2 > total and not any(r["why"] == "not checked yet" for r in rows):
                    # fail safe: an install whose stock list does not match its own maps (other game version / language) would
                    # show its stock maps as custom. Nothing is guessed: none is listed, the note says why.
                    note = ("only %d of this install's %d maps are known stock maps (another game version?): cannot tell stock "
                            "maps from custom ones, none listed" % (total - len(rows), total))
                    rows = []
                o = {"game": g["game"], "kind": g["kind"], "rules": g["rules"], "title": g["title"], "supported": bool(g["supported"]),
                     "reason": g["reason"], "note": note, "maps": rows}
                if g.get("mode"):
                    o["mode"] = g["mode"]
                groups.append(o)
            return {"v": V, "rev": self.rev, "pending": self.pending, "groups": groups}
