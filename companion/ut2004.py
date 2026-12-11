"""Unreal Tournament 2004 game module (BYOG): `models=ut2004.<map>` -> GUP1 pack (pack format v2, DXT) built from the player's OWN install.

Same wiring as nfsu2.py / unitygame.py: a game object of the plug-in protocol (plugins.py GAME PROTOCOL; registered built in by plugins.load_all),
a PackBuilder with the models.run_job build() signature that runs tools/ut2004_pack.py as a low priority subprocess (@plan / @progress lines),
cache keys per stage and the fmt=2 negotiation of unitygame (a request with fmt=2 becomes the internal spec <spec>@v2).

Request:  [GSVR-REQ] models=ut2004.dm-example [fmt=2] [req=<id>]      (map = the .ut2 file name without extension, lower case)
Cache (<cache dir>):
  ut2004-<map>-<inputhash16>-<version>[-v1].gup         the pack. inputhash = size + mtime of the map file + every package file of the install the converter
                                                         reads (Textures / StaticMeshes of the install) + the converter source, so a changed install or an update rebuilds
  ut2004-work/tex-*.bin                                  stage: converted textures (key = package file stats + object + cap + converter version)
  ut2004-work/meshes/<key>/                              stage: umodel static mesh exports per package (key = package file stats + converter version)
Nothing of the game is shipped: the converter reads the install read only and the packs live in the player's cache.
"""

import cacheguard
from cacheguard import open_cache as open
import hashlib, json, os, re, shlex, subprocess, sys, time

import buildprog, convequiv, runtime, ut2004_ucc

MOD = "ut2004"
NAME = "Unreal Tournament 2004"
CONVERTER = "ut2004_pack.py"
CONVERTER_FILES = ("ut2004_pack.py", "ut2004_pkg.py", "ut2004_level.py", "ut2004_assets.py", "ut2004_light.py", "ut2004_sm.py", "ut2004_models.py", "ut2004_skel.py", "ut2004_sound.py", "ut2004_ui.py", "ut2004_ui_layout.py")
STEAM_APPID = 13230
SETTING = "ut2004_root"
V2_SUFFIX = "@v2"
GET_URL = "https://www.oldunreal.com/downloads/ut2004/full-game-installers/"          # official OldUnreal page; the GUI button only opens it in the browser
HINT = "Unreal Tournament 2004 not found: install it (Steam app 13230 / GOG) or start the companion with --ut2004-root <folder>"
SPEC_RE = re.compile(r"^ut2004\.([a-z0-9][a-z0-9_\-]{0,39})(@v2)?$")
SETTINGS = {SETTING: ""}
ROOT_SETTING = SETTING
FIRSTRUN = False
NEIGHBOURS = False
SPARE_PREFIX = "ut2004"
spare_prefix = SPARE_PREFIX


def parse_spec(spec):
    """'ut2004.<map>' (or '...@v2') -> map name or None"""
    m = SPEC_RE.match((spec or "").lower())
    return m.group(1) if m else None


def spec_fmt(spec):
    return 2 if str(spec or "").endswith(V2_SUFFIX) else 1


def spec_v2(spec, fmt):
    """the companion's fmt negotiation (like unitygame): fmt >= 2 marks the spec @v2 (DXT pack), anything else keeps the v1 pack (RGBA32, <= 512 px)"""
    return spec + V2_SUFFIX if fmt >= 2 and parse_spec(spec) is not None and not spec.endswith(V2_SUFFIX) else spec


def owns(spec):
    return (spec or "").lower().split(".", 1)[0].split("@", 1)[0] == MOD


def is_install(root):
    """a UT2004 install = Maps + System + Textures folders with .ut2 / .utx files"""
    try:
        return all(os.path.isdir(os.path.join(root, d)) for d in ("Maps", "System", "Textures")) and any(f.lower().endswith(".ut2") for f in os.listdir(os.path.join(root, "Maps")))
    except OSError:
        return False


def _extra_roots():
    """other places a UT2004 install lives: original / OldUnreal 3374 installer (registry 'Unreal Technology\\Installed Apps\\UT2004' Folder, Program Files, macOS app support, Linux home)"""
    out = []
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in (r"SOFTWARE\Unreal Technology\Installed Apps\UT2004", r"SOFTWARE\WOW6432Node\Unreal Technology\Installed Apps\UT2004"):
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        out.append(winreg.QueryValueEx(k, "Folder")[0])
                except OSError:
                    pass
    except ImportError:
        pass
    h = os.path.expanduser("~")
    out += [r"C:\Program Files (x86)\Unreal Tournament 2004", r"C:\Program Files\Unreal Tournament 2004", r"C:\Program Files (x86)\UT2004",
            h + "/Library/Application Support/UT2004", h + "/.ut2004", h + "/UT2004", h + "/Games/UT2004", "/Applications/UT2004", h + "/.local/share/UT2004"]
    return out


def find_installs(manual=None, steam_root=None):
    out, seen = [], set()

    def add(p, src):
        if p and os.path.normcase(os.path.abspath(p)) not in seen and is_install(p):
            seen.add(os.path.normcase(os.path.abspath(p))); out.append((os.path.abspath(p), src))
    for m in ([manual] if isinstance(manual, str) else list(manual or [])):
        add(m, "manual")
    try:
        import steam
        root = steam_root if steam_root is not None else steam.find_steam_root()
        for lib in steam.library_folders(root) if root else []:
            mf = steam.read_manifest(lib, STEAM_APPID)
            if mf and mf["installed"]:
                add(os.path.join(lib, "steamapps", "common", mf["installdir"] or "Unreal Tournament 2004"), "steam")
    except Exception:                                    # noqa: BLE001 - a broken Steam folder never stops the scan
        pass
    for p in _extra_roots():
        add(p, "install-folder")
    for p in (r"C:\GOG Games\Unreal Tournament 2004", r"C:\Program Files (x86)\GOG Galaxy\Games\Unreal Tournament 2004", r"C:\UT2004",
              os.path.expanduser("~/Library/Application Support/Steam/steamapps/common/Unreal Tournament 2004")):
        add(p, "install-folder")
    return out


def ownership(manual=None, steam_root=None):
    found = find_installs(manual, steam_root)
    ent = {"appid": STEAM_APPID, "name": NAME, "allowed": False, "source": "none", "game_root": None, "reason": "no Unreal Tournament 2004 install found (Steam app 13230, GOG or --ut2004-root)"}
    if found:
        ent.update(allowed=True, game_root=found[0][0], source="manual-override" if found[0][1] == "manual" else found[0][1], reason="%s install" % found[0][1])
    return {MOD: ent}


def map_names(root):
    """DM maps of the install: file name (lower case, no extension) of every Maps/DM-*.ut2"""
    try:
        return sorted(os.path.splitext(f)[0].lower() for f in os.listdir(os.path.join(root, "Maps")) if f.lower().endswith(".ut2") and f.lower().startswith("dm-"))
    except OSError:
        return []


def build_index(own):
    e = own.get(MOD)
    if not e or not e.get("allowed"):
        return {}
    return {MOD: {"appid": STEAM_APPID, "name": NAME, "game_root": e["game_root"], "maps": {n: {"title": n, "size": 0, "dir": "Maps"} for n in map_names(e["game_root"])}}}


def game_entry(own):
    e = own.get(MOD)
    if e is None:
        return None
    g = {"id": MOD, "name": NAME, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [], "setting": SETTING, "hint": ""}
    if g["found"]:
        g["root"] = e.get("game_root") or ""
        g["source"] = {"manual-override": "manual", "steam": "steam-manifest"}.get(e.get("source"), "install-folder")
    else:
        g["hint"] = HINT; g["get_url"] = GET_URL
    return g


# ---- converter version / cache keys
def source_version(tools=None):
    """sha1 over the converter files -> 'u-<12 hex>' (an update of any of them rebuilds every pack)"""
    tools = tools or runtime.tools_dir()
    h = hashlib.sha1()
    for f in CONVERTER_FILES:
        try:
            with open(os.path.join(tools, f), "rb") as fh:
                h.update(f.encode() + b"\0" + hashlib.sha256(fh.read()).digest())
        except OSError:
            return "u-unknown"
    return "u-" + h.hexdigest()[:12]


def conv_rev(tools=None):
    """comp-conv: tools/ut2004_pack.py VERSION = "ut2004pack-<n>" (what a world may require with minrev=); 0 = unknown"""
    try:
        with open(os.path.join(tools or runtime.tools_dir(), CONVERTER), "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = re.match(r"VERSION\s*=\s*[\"']ut2004pack-(\d+)", line)
                if m:
                    return int(m.group(1))
    except OSError:
        pass
    return 0


def input_files(root, mapname):
    """(rel path, size, mtime) of the files a map pack depends on: the map and the package files of the install the converter may read"""
    out = []
    for d in ("Maps", "Textures", "StaticMeshes", "System", "Sounds"):
        base = os.path.join(root, d)
        try:
            names = sorted(os.listdir(base))
        except OSError:
            continue
        for f in names:
            low = f.lower()
            if d == "Maps" and low != mapname + ".ut2":
                continue
            if low.endswith((".ut2", ".utx", ".usx", ".u", ".uax", ".int")):
                try:
                    st = os.stat(os.path.join(base, f))
                except OSError:
                    continue
                out.append(("%s/%s" % (d, low), st.st_size, int(st.st_mtime)))
    return out


class PackBuilder:
    """tools/ut2004_pack.py build <map> --game-root <install> --out <tmp> as a subprocess; same build() signature as models.ModelBuilder / nfsu2.PackBuilder"""

    def __init__(self, converter=None, timeout=1800, frozen=None, python=None, umodel=None, ucc=None):
        self.ucc = ucc                                   # argv prefix of the UCC exporter (tests); None = the install's UCC.exe on Windows
        self.converter = os.path.abspath(converter or os.path.join(runtime.tools_dir(), CONVERTER))
        self.python = python or sys.executable
        self.frozen = runtime.FROZEN if frozen is None else frozen
        self.timeout = timeout
        self.umodel = umodel or os.environ.get("UMODEL") or self.bundled_umodel() or ""      # skeletal weapon / bot meshes need UE Viewer: the build bundles it (tools/umodel)
        self.template = runtime.script_prefix(self.frozen) + " build {map} --game-root {game_root} --out {out} --cache {cache} --fmt {fmt}"
        self.raw_version = "v-" + hashlib.sha1((source_version(os.path.dirname(self.converter)) + "|" + self.template).encode()).hexdigest()[:12]
        self.version = convequiv.canonical(CONVERTER, self.raw_version)      # a byte-identical converter update keeps the packs (convequiv.py)

    @staticmethod
    def bundled_umodel():
        for n in ("umodel.exe", "umodel"):
            f = os.path.join(runtime.tools_dir(), "umodel", n)
            if os.path.isfile(f):
                return f
        return None

    def mod_version(self, mod):
        return self.version

    def argv(self, **kw):
        out = [tok.format(python=self.python, converter=self.converter, **kw) for tok in shlex.split(self.template, posix=True)]
        if self.umodel:
            out += ["--umodel", self.umodel]
        if out and out[0] == self.python and "-X" not in out[1:3] and not self.frozen:
            out[1:1] = ["-X", "utf8"]
        return out

    @staticmethod
    def rules_file(cache_dir, game_root):
        """rules JSON of this install: env UT2004_RULES (a hand-made export, e.g. from the maintainer's own UCC run) or the companion's own UCC export in the cache; None = none yet"""
        e = os.environ.get("UT2004_RULES")
        return e if e and os.path.isfile(e) else ut2004_ucc.rules_path(cache_dir, game_root)

    def cache_key(self, cache_dir, mod, game_root):
        """(key, final path): stat only (no converter run), the same key build() uses"""
        name = parse_spec(mod)
        if name is None:
            raise RuntimeError("bad ut2004 pack spec (ut2004.<map>, e.g. ut2004.dm-example)")
        h = hashlib.sha1()
        for rel, size, mtime in input_files(game_root, name):
            h.update(("%s\0%d\0%d\n" % (rel, size, mtime)).encode())
        key = "%s-%s-%s-%s%s%s" % (MOD, name, h.hexdigest()[:16], self.version, ut2004_ucc.rules_tag(self.rules_file(cache_dir, game_root)), "" if spec_fmt(mod) == 2 else "-v1")
        return key, os.path.join(cache_dir, key + ".gup")

    def cache_path(self, cache_dir, mod, game_root):
        return self.cache_key(cache_dir, mod, game_root)[1]

    @cacheguard.protected_build
    def build(self, cache_dir, mod, game_root, log=print):
        t0 = time.monotonic()
        os.makedirs(cache_dir, exist_ok=True)
        name = parse_spec(mod)
        if name is None:
            raise RuntimeError("bad ut2004 pack spec (ut2004.<map>, e.g. ut2004.dm-example)")
        rules = self.rules_file(cache_dir, game_root) or ut2004_ucc.export_rules(game_root, cache_dir, log, ucc=self.ucc)     # once per install; None = skipped / failed (pack builds without rules)
        key, final = self.cache_key(cache_dir, mod, game_root)
        if os.path.isfile(final):
            try:
                size = validate_pack(final)
                os.utime(final, None)
                return dict(path=final, size=size, key=key, cached=True, parts=_load_parts(final), seconds=round(time.monotonic() - t0, 3))
            except RuntimeError as e:
                log("ut2004: cached pack rejected (%s), rebuilding" % e)
                os.remove(final)
        tmp = os.path.join(cache_dir, key + ".tmp")
        work = os.path.join(cache_dir, "ut2004-work")
        argv = self.argv(map=name, game_root=game_root, out=tmp, cache=work, fmt=spec_fmt(mod))
        if rules:
            argv += ["--rules", rules]
        log("ut2004 build: " + " ".join(shlex.quote(a) for a in argv))
        try:
            with buildprog.TRACKER.job("models", MOD, name) as job:
                r = buildprog.run(argv, self.timeout, on_line=job.feed, **runtime.low_priority_kwargs(), cwd=cache_dir, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise RuntimeError("ut2004 converter timeout after %ds" % self.timeout)
        except OSError as e:
            raise RuntimeError("ut2004 converter failed to start: %s" % e)
        for line in [x for x in (r.stdout + r.stderr).strip().splitlines() if not x.startswith("@")][-3:]:
            log("  ut2004_pack: " + line[:300])
        warnings = [x.split("DEGRADED:", 1)[1].strip() for x in (r.stdout + r.stderr).splitlines() if "DEGRADED:" in x]
        for w in warnings:
            log("ut2004 WARNING: model library degraded - world shows placeholders for weapons / bots: " + w)
        if r.returncode != 0:
            tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["?"]
            raise RuntimeError("ut2004 converter exit %d: %s" % (r.returncode, tail[0][:200]))
        if not os.path.isfile(tmp) or cacheguard.size(tmp) == 0:
            raise RuntimeError("ut2004 converter produced no output")
        try:
            size = validate_pack(tmp)
        except RuntimeError as e:
            os.remove(tmp)
            raise RuntimeError("ut2004 pack rejected: %s" % e)
        parts = _adopt_parts(tmp, final)
        os.replace(tmp, final)
        _prune(cache_dir, final, name, log)
        return dict(path=final, size=size, key=key, cached=False, parts=parts, seconds=round(time.monotonic() - t0, 3), warnings=warnings)


def validate_pack(path):
    """-> size. RuntimeError on a bad GUP1 pack (unitygame.validate_pack: sizes, indices, node / material / texture references)"""
    import unitygame
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        unitygame.validate_pack(data)
    except unitygame.UnityGameError as e:
        raise RuntimeError(str(e))
    return len(data)


def _adopt_parts(tmp, final):
    """extra packs the converter wrote next to <tmp> (<tmp>.parts.json lists them) move next to the final pack; -> [dict(name, kind, size, sha, count, path)]"""
    mf = tmp + ".parts.json"
    if not os.path.isfile(mf):
        return []
    with open(mf, encoding="utf-8") as fh:
        parts = json.load(fh)
    out = []
    for p in parts:
        dst = "%s.%s.gup" % (final[:-4], p["name"])
        os.replace(os.path.join(os.path.dirname(tmp), p["file"]), dst)
        out.append(dict(name=p["name"], kind=p["kind"], size=p["size"], sha=p["sha"], count=p["count"], path=dst))
    with open(final + ".parts.json", "w", encoding="utf-8") as fh:
        json.dump([{k: v for k, v in p.items()} for p in out], fh)
    os.remove(mf)
    return out


def _load_parts(final):
    try:
        with open(final + ".parts.json", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def _prune(cache_dir, keep, name, log, keep_n=3):
    """superseded packs of the same map (another converter version / input hash) are dead weight: keep the newest keep_n files per map"""
    try:
        names = [f for f in os.listdir(cache_dir) if f.startswith("%s-%s-" % (MOD, name)) and f.endswith(".gup") and ".gup" == f[-4:] and f.count(".") == 1]
    except OSError:
        return
    ent = sorted(((os.stat(os.path.join(cache_dir, f)).st_mtime, f) for f in names), reverse=True)
    for _m, f in ent[keep_n:]:
        p = os.path.join(cache_dir, f)
        if os.path.abspath(p) != os.path.abspath(keep):
            try:
                os.remove(p); log("ut2004: pruned " + f)
            except OSError:
                pass


# ---- plug-in game protocol (plugins.py)
def add_args(ap):
    ap.add_argument("--ut2004-root", default=None, help="Unreal Tournament 2004 install folder (Maps / System / Textures)")
    ap.add_argument("--no-ut2004", action="store_true", help="do not look for Unreal Tournament 2004")
    ap.add_argument("--umodel", default=None, help="UE Viewer (umodel) binary used to export UT2004 static meshes (or env UMODEL)")


def gui_args(settings):
    root = (settings or {}).get(SETTING)
    return ["--ut2004-root", root] if root else []


def scan(args):
    """-> (ownership, index) for the companion scan"""
    if getattr(args, "no_ut2004", False):
        return {}, {}
    own = ownership(getattr(args, "ut2004_root", None), getattr(args, "steam_root", None))
    return own, build_index(own)


def conv_rev_all():
    return conv_rev()


def ensure(state):
    """create the pack builder once the index has the game (state.xg[MOD]["builder"])"""
    with state.lock:
        have = MOD in state.index
    slot = state.xg.setdefault(MOD, {})
    if have and "builder" not in slot:
        slot["builder"] = PackBuilder(umodel=getattr(state.args, "umodel", None))


def models_conv(state):
    return state.xg.get(MOD, {}).get("builder")


def validate_folder(path):
    """GUI folder check -> (ok, folder-or-message)"""
    return (True, path) if is_install(path) else (False, "not a Unreal Tournament 2004 folder (Maps / System / Textures)")


def status(state, d):
    return None
