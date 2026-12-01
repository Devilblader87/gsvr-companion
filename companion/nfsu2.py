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
  [GSVR-REQ] models=nfsu2.track.<r><ev> req=<n> -> GSN1 track pack (TRACKS/STREAML4R<r>.BUN corridor of event <ev> + collision quads + lap path +
                                                  start line), e.g. nfsu2.track.c4301
  [GSVR-REQ] models=nfsu2.city.<r> req=<n>      -> GSC1 open-city index of region <r> (road graph of all event routes, streaming tiles with box / size /
                                                  neighbours, ambient traffic loop routes), e.g. nfsu2.city.a (docs/nfsu2_city.md)
  [GSVR-REQ] models=nfsu2.tile.<r><n> req=<n>   -> GSN1 track pack of streaming tile <n> of that city plan (shared city coordinate frame), e.g. nfsu2.tile.a17
status.json "ownership": {"nfsu2": true} once an install with SPEED2.EXE + GLOBAL/GLOBALB.BUN + CARS/ was found; /index.json "nfsu2" lists the
cars (lower-case ids of CARS/<NAME>/GEOMETRY.BIN with a physics record), ROOMS and TRACKS the install has.

An install is found, in this order:
  1. explicit roots (--nfsu2-root, also a folder the player chose), source "manual"
  2. the Windows registry keys of the EA installer (HKLM [WOW6432Node\\]EA GAMES\\Need for Speed Underground 2: "Install Dir"), source "registry"
  3. the default folder <Program Files (x86)>\\EA GAMES\\Need for Speed Underground 2 (and Program Files), source "default"
Nothing is copied or executed: the converter reads the files in place (never SPEED2.EXE), the packs go to the companion cache.
"""
import hashlib, os, re, shlex, struct, subprocess, sys, time

import buildprog, builder, runtime

MOD = "nfsu2"
NAME = "Need for Speed Underground 2"
CONVERTER = "nfsu2_pack.py"
SOURCE_FILE = "nfsu2_SOURCE.txt"
MAX_PACK = 100 * 1024 * 1024
ROOMS = ("crib01", "carlot01", "showroom", "paintshop01", "partsshop01", "perfshop01", "audioshop01", "megaloshop01")
TRACKS = ("c4301", "a4011")               # events the world knows (L4RC drift-arena circuit, L4RA Bayview downtown circuit); others build too if the files exist
REG = (("HKLM", r"SOFTWARE\WOW6432Node\EA GAMES\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\EA GAMES\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\WOW6432Node\Electronic Arts\Need for Speed Underground 2", "Install Dir"),
       ("HKLM", r"SOFTWARE\WOW6432Node\EA GAMES\Need for Speed Underground 2", "InstallDir"))
DEFAULT_SUB = os.path.join("EA GAMES", "Need for Speed Underground 2")
SPEC = re.compile(r"^nfsu2\.(car|room|track|sound|tune|city|tile)\.([a-z0-9_]{1,16})$")
SOUND_SETS = ("skid", "nos", "turbo", "shift", "crash", "env", "fx")            # + engine<NN> (NN = 00..40: the car's 8 rpm loops + switch sounds)
SOUND_CONVERTER = "nfsu2_sound.py"
PACK_FILE = re.compile(r"^nfsu2-(car|room|track|sound|tune|city|tile)-([a-z0-9_]{1,16})-[0-9a-f]{16}-(v-[0-9a-f]{12}.*)\.gsn$")
KEEP = 100                                 # GSN1 packs kept in the cache besides the pinned garage packs (car ~4.6 MB, room ~11 MB, track ~8 MB, tune ~8.5 MB, sound sets)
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


def ci_path(root, *names):
    """case-insensitive path below root (None when a part is missing): installs copied off Windows keep their case, the GSVR cache may sit on
    a case-sensitive file system."""
    cur = root
    for n in names:
        try:
            hit = next((e for e in os.listdir(cur) if e.lower() == n.lower()), None)
        except OSError:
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


def rooms_in(root):
    return [r for r in ROOMS if ci_path(root, "FRONTEND", "PLATFORMS", r + ".bin")]


def tracks_in(root):
    out = []
    for t in TRACKS:
        if ci_path(root, "TRACKS", "STREAML4R%s.BUN" % t[0]) and ci_path(root, "TRACKS", "ROUTESL4R%s" % t[0], "Paths%s.bin" % t[1:]):
            out.append(t)
    return out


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


def build_index(own):
    """-> {"nfsu2": {appid, name, game_root, maps: {}, cars, rooms, tracks}} for an allowed install (no map route: the packs go through models=)."""
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    root = e["game_root"]
    return {MOD: {"appid": 0, "name": NAME, "game_root": root, "maps": {}, "cars": cars_in(root), "rooms": rooms_in(root), "tracks": tracks_in(root), "sounds": sounds_in(root)}}


def parse_spec(mod):
    """'nfsu2.car.350z' -> ('car', '350z'); anything else -> RuntimeError (the request text is untrusted)."""
    m = SPEC.match((mod or "").lower())
    if not m:
        raise RuntimeError("bad nfsu2 pack spec (nfsu2.car.<id> / nfsu2.tune.<id> / nfsu2.room.<room> / nfsu2.track.<region><event>)")
    kind, ident = m.group(1), m.group(2)
    if kind == "room" and ident not in ROOMS:
        raise RuntimeError(f"unknown room '{ident}'")
    if kind == "track" and not re.match(r"^[abcdfghr][0-9]{4}$", ident):
        raise RuntimeError(f"bad track '{ident}'")
    if kind == "sound" and ident not in SOUND_SETS and not re.match(r"^engine(?:[0-3][0-9]|40)$", ident):
        raise RuntimeError(f"unknown sound set '{ident}'")
    if kind == "city" and not re.match(r"^[abcdfghr]$", ident):
        raise RuntimeError(f"bad city region '{ident}'")
    if kind == "tile" and not re.match(r"^[abcdfghr][0-9]{1,4}$", ident):
        raise RuntimeError(f"bad city tile '{ident}'")
    return kind, ident


def input_files(root, kind, ident):
    """files the converter reads for one pack (cache key) -> [(rel, size, mtime)]; RuntimeError when the pack's own file is missing."""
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
    want = [("GLOBAL", "GLOBALB.BUN")]
    if kind == "tune":
        main = ("CARS", ident, "GEOMETRY.BIN")
        want += [("CARS", "SPOILER", "GEOMETRY.BIN")]
        wd = ci_path(root, "CARS", "WHEELS")
        if wd:
            want += [("CARS", os.path.basename(wd), f) for f in sorted(os.listdir(wd)) if f.upper().startswith("GEOMETRY_") and f.upper().endswith(".BIN")]
    elif kind == "car":
        main = ("CARS", ident, "GEOMETRY.BIN")
        want += [("GLOBAL", "InGameRace.bun"), ("GLOBAL", "InGameCommon.bun"), ("GLOBAL", "HUD_CustomTextures_00.bin")]   # HUD atlas (optional)
    elif kind == "room":
        main = ("FRONTEND", "PLATFORMS", ident + ".bin")
    elif kind in ("city", "tile"):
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
    size = os.path.getsize(path)
    if size > MAX_PACK:
        raise RuntimeError(f"pack too large for VRChat ({size} > {MAX_PACK} bytes)")
    with open(path, "rb") as fh:
        b = fh.read(32)
        if b[:4] == b"GSNS":                                                  # sound pack (tools/nfsu2_sound.py): its own header / directory / bounds check
            fh.close()
            return _validate_sound(path)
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


def _validate_sound(path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("nfsu2_sound", os.path.join(runtime.tools_dir(), SOUND_CONVERTER))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        return mod.validate_header(path)
    except mod.SoundError as e:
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


def source_version(tools=None):
    """sha1 over tools/nfsu2_SOURCE.txt (nfsu2-decomp commit + per-file sha256) -> 'n-<12 hex>': only a converter sync rebuilds the packs.
    The frozen build did not bundle the file (constant 'n-unknown' = stale cached packs after a converter update): without it the
    nfsu2_*.py converter files are hashed instead."""
    tools = tools or runtime.tools_dir()
    try:
        with open(os.path.join(tools, SOURCE_FILE), "rb") as fh:
            return "n-" + hashlib.sha1(fh.read()).hexdigest()[:12]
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
        self.version = "v-" + hashlib.sha1((source_version() + "|" + self.template).encode()).hexdigest()[:12]
        self.pinned = frozenset()          # nfsu2-preload: {(kind, ident)} the background pre-build keeps (nfsprebuild.pinned_specs): never pruned, not counted in KEEP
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

    def prune(self, cache_dir, keep_path, log=print):
        """oldest packs beyond KEEP go. Pinned garage packs of the CURRENT converter version (self.pinned) are exempt and not counted; a pinned spec of an
        older converter version is an ordinary (old) pack."""
        try:
            packs = sorted((os.path.getmtime(os.path.join(cache_dir, f)), f) for f in os.listdir(cache_dir)
                           if f.startswith(MOD + "-") and f.endswith(".gsn"))
        except OSError:
            return
        if self.pinned:
            packs = [(m, f) for m, f in packs if not self.is_pinned(f)]
        for _m, f in packs[:-KEEP]:
            if os.path.join(cache_dir, f) != keep_path:
                try:
                    os.remove(os.path.join(cache_dir, f))
                    log(f"nfsu2: dropped old pack {f}")
                except OSError:
                    pass

    def is_pinned(self, filename):
        """nfsu2-<kind>-<ident>-<inputhash16>-<version>[-zfix].gsn of a pinned spec and of this converter version"""
        m = PACK_FILE.match(filename)
        return bool(m) and (m.group(1), m.group(2)) in self.pinned and m.group(3) == self.version

    def build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        os.makedirs(cache_dir, exist_ok=True)
        kind, ident = parse_spec(mod)
        h = hashlib.sha1()
        for rel, size, mtime in input_files(game_root, kind, ident):
            h.update(f"{rel}\0{size}\0{mtime}\n".encode())
        key = f"{MOD}-{kind}-{ident}-{h.hexdigest()[:16]}-{self.version}"
        final = os.path.join(cache_dir, key + ".gsn")
        if os.path.isfile(final):
            try:
                size = validate_pack(final)
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log(f"nfsu2: cached pack rejected ({e}), rebuilding")
                os.remove(final)
        tmp = os.path.join(cache_dir, key + ".tmp")
        argv = self.argv(kind=kind, ident=ident, game_root=game_root, out=tmp)
        if kind == "sound":                                           # tools/nfsu2_sound.py build <set> (own converter script, same low priority subprocess)
            sc = os.path.join(os.path.dirname(self.converter), SOUND_CONVERTER)
            argv = [tok.format(python=self.python, converter=sc, ident=ident, game_root=game_root, out=tmp)
                    for tok in shlex.split(runtime.script_prefix(self.frozen) + " build {ident} --game-root {game_root} --out {out}", posix=True)]
            if argv and argv[0] == self.python and "-X" not in argv[1:3] and not self.frozen:
                argv[1:1] = ["-X", "utf8"]
        log("nfsu2 build: " + " ".join(shlex.quote(a) for a in argv))
        try:
            with buildprog.TRACKER.job("models", MOD, f"{kind} {ident}") as job:
                r = buildprog.run(argv, self.timeout, on_line=job.feed, **runtime.low_priority_kwargs(), cwd=cache_dir, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"nfsu2 converter timeout after {self.timeout}s")
        except OSError as e:
            raise RuntimeError(f"nfsu2 converter failed to start: {e}")
        for line in [x for x in (r.stdout + r.stderr).strip().splitlines() if not x.startswith("@")][-3:]:
            log("  nfsu2_pack: " + line[:300])
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
            raise RuntimeError(f"nfsu2 converter exit {r.returncode}: {tail[0][:200]}")
        if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            raise RuntimeError("nfsu2 converter produced no output")
        try:
            size = validate_pack(tmp)
        except RuntimeError as e:
            os.remove(tmp)
            raise RuntimeError(f"nfsu2 pack rejected: {e}")
        if self.zfix:
            builder.zfix_postpass(tmp, os.path.dirname(self.converter), self.python, self.frozen, log, self.timeout)
            size = os.path.getsize(tmp)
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
