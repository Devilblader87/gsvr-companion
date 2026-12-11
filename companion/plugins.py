"""Optional plug-in modules for the GSVR companion (stdlib only).

A plug-in is a folder `<name>/` with a `module.json` and a `gsvr_plugin.py` that defines `register(api)`. The public companion never
contains a plug-in; builds and installs that ship one put it into a `private_modules/` folder. Where the loader looks (first hit of
each folder name wins, a broken or incompatible module is skipped and never stops the app):
  1. every folder of the env var GSVR_PRIVATE_MODULES (os.pathsep list; each folder holds the module folders)
  2. <install root>/private_modules   (next to the exe / the checkout)
  3. <bundle dir>/private_modules      (frozen build data: _internal/private_modules)

module.json: {"name": "demo", "api": 1, "tools": ["x_pack.py"], "hidden_imports": ["x"], "title": "Demo"}
  api    = PLUGIN_API the module was written for (must equal PLUGIN_API here, else skipped)
  tools  = informational: converter scripts in `<module>/tools/` (register them with api.add_converter)
  hidden_imports = extra modules the PyInstaller build must analyse

register(api) may call (all optional):
  api.add_registry_game(descriptor, world=None, progress=None, preconvert_mods=(), before=None)
                                 descriptors for Games / Status, fallback Worlds, map progress and pre-conversion
  api.register_game(game)          a game object with the optional members below (duck typed, see GAME PROTOCOL)
  api.add_strings({key: (en, de, ja)})   texts for the catalogue (i18n)
  api.add_world(key, world_id, name, game_ids)   one more world row (worlds.py)
  api.add_menu_entry(id, label, callback)   an entry in the tray menu
  api.hook(name, fn)               a named hook (see HOOKS)
  api.add_converter(script)        allow `--run-converter <module>/tools/<script>` (the module's own tools folder)

GAME PROTOCOL (every member optional except MOD):
  MOD                          mod / game id used in `models=<mod>` and `map=<mod>/<name>` requests
  SETTINGS = {key: default}    gui.json keys (the first run + settings tab keep them)
  ROOT_SETTING = "key"         the gui.json key that holds the install folder the player chose
  FIRSTRUN = True              the game takes part in the first-run list
  SPAWN_MAP = "name"           the map the hub portal prewarm starts with
  NEIGHBOURS = False           True: the changelevel neighbour pre-conversion applies
  add_args(ap)                 more command line options for the companion
  gui_args(settings) -> [str]  command line options from the gui.json dict
  ownership(args) -> {mod: entry};  build_index(own) -> {mod: index};  game_entry(own) -> dict | None
  conv_rev() -> int            converter revision (status.json "conv")
  owns(spec) -> bool           a `models=` spec belongs to this game
  ensure(state)                (re)create the converters once the index has the game
  start(state, stop)           start the background work of the game
  status(state, d) -> hub dict | None     add keys to status.json `d`; the return value goes to the hub summary
  game_progress(state, d) -> dict | None  one status.json "game_progress".games row (or {id: row}); see gameprogress.py
  game_control(state, action)             "pause" | "convert" from the GUI Games overview (optional; own scheduler)
  handle_cmd(state, cmd) / models_conv(state) / map_conv(state) / before_map(state, name) / before_models(state, job, token)
  preempt_models(state, job) / rescan_for(state) / prewarm_mods(state) / spare_prefix
  validate_folder(path) -> (ok, folder-or-message) / not_found_key / bad_key / help_key
  progress_text(status) -> str / wait_for(state) -> bool

HOOKS (first non-None answer wins for `first`, every fn runs for `call`, results chain for `apply`):
  update.check(controller) -> result | None        update.client(controller, info) -> client | None
  update.result(result) -> result                  update.install_guard(check)  (raise to refuse)
  about.label() -> str                             log_dir(path)   the VRChat log folder became known
  progress.collect(state, d) -> {id: row} | None   extra gameprogress rows (a module without a registered game)
  cli.run_converter_extra() -> [script]
"""
import importlib
import importlib.util
import json
import os
import sys

PLUGIN_API = 1
ENV = "GSVR_PRIVATE_MODULES"
DIRNAME = "private_modules"
MANIFEST = "module.json"
ENTRY = "gsvr_plugin.py"
BUILTIN_GAMES = ("ut2004", "gtavc")        # companion modules of the public build that follow the game protocol (BYOG); registered only by the default search (dirs=None)

_games, _strings, _worlds, _menu, _hooks, _converters, _conv_dirs = [], {}, {}, [], {}, [], []
LOADED, SKIPPED, SEARCHED = [], [], []
_loaded = False


class PluginAPI:
    def __init__(self, name, folder=None):
        self.name = name
        self.folder = folder

    def register_game(self, game):
        if not isinstance(getattr(game, "MOD", None), str) or not game.MOD:
            raise ValueError("game without MOD")
        if any(g.MOD == game.MOD for g in _games):
            raise ValueError("duplicate game " + game.MOD)
        _games.append(game)
        for k, v in dict(getattr(game, "STRINGS", None) or {}).items():
            _strings[k] = v
        w = getattr(game, "WORLD", None)
        if w:
            self.add_world(*w)

    def add_registry_game(self, descriptor, world=None, progress=None, preconvert_mods=(), before=None):
        """Register a gamereg.Game and optional fallback world / map progress / scheduler mods.

        world: (key, world_id, name, game_ids, private); an installed world covering
        these games supersedes this fallback. progress: (id, name, mod, extension,
        compiled_cache_regex, prefix_function), consumed by gameprogress. `before`
        optionally preserves a legacy display position. Registrations follow the
        loader's normal rollback/reset lifecycle because they are stored as hooks.
        """
        def add_game(rows):
            if any(g.id == descriptor.id for g in rows):
                raise ValueError("duplicate registry game " + descriptor.id)
            pos = next((i for i, g in enumerate(rows) if g.id == before), len(rows))
            return rows[:pos] + [descriptor] + rows[pos:]

        self.hook("registry.games", add_game)
        if world is not None:
            key, wid, name, gids, private = world
            self.hook("registry.worlds", lambda rows: {**rows, key: (wid, name, tuple(gids), private)})
        if progress is not None:
            self.hook("registry.progress", lambda rows: rows + [tuple(progress)])
        mods = tuple(preconvert_mods)
        if mods:
            self.hook("registry.preconvert", lambda rows: rows + list(mods))

    def add_strings(self, catalog):
        _strings.update(catalog)

    def add_world(self, key, world_id, name, game_ids):
        _worlds[key] = (world_id, name, tuple(game_ids))

    def add_menu_entry(self, entry_id, label, callback):
        _menu.append((entry_id, label, callback))

    def hook(self, name, fn):
        _hooks.setdefault(name, []).append(fn)

    def add_converter(self, script):
        if os.path.basename(script) != script or not script.endswith(".py"):
            raise ValueError("converter must be a plain script name")
        _converters.append(script)
        d = os.path.join(self.folder, "tools") if self.folder else None
        if d and os.path.isdir(d) and d not in _conv_dirs:
            _conv_dirs.append(d)


def search_dirs(extra=None):
    out = []
    for d in list(extra or []) + [p for p in os.environ.get(ENV, "").split(os.pathsep) if p]:
        out.append(d)
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(here)
    out.append(os.path.join(root, DIRNAME))
    out.append(os.path.join(getattr(sys, "_MEIPASS", root), DIRNAME))
    seen, res = set(), []
    for d in out:
        d = os.path.abspath(d)
        if d not in seen:
            seen.add(d)
            res.append(d)
    return res


def read_manifest(folder):
    with open(os.path.join(folder, MANIFEST), encoding="utf-8") as fh:
        m = json.load(fh)
    if not isinstance(m, dict) or not isinstance(m.get("name"), str) or not m["name"].isidentifier():
        raise ValueError("bad module.json (name)")
    return m


def discover(dirs):
    """-> [(name, folder, manifest)] of every loadable-looking module folder (first folder name wins)"""
    found, names = [], set()
    for d in dirs:
        try:
            subs = sorted(os.listdir(d))
        except OSError:
            continue
        for s in subs:
            f = os.path.join(d, s)
            if s.startswith((".", "_")) or not os.path.isfile(os.path.join(f, MANIFEST)):
                continue
            if s in names:
                continue
            names.add(s)
            try:
                found.append((s, f, read_manifest(f)))
            except (OSError, ValueError) as e:
                SKIPPED.append((s, "manifest: %s" % e))
    return found


def _load_one(name, folder, manifest):
    if manifest.get("api") != PLUGIN_API:
        raise ValueError("module api %r, core api %d" % (manifest.get("api"), PLUGIN_API))
    entry = os.path.join(folder, ENTRY)
    if not os.path.isfile(entry):
        raise ValueError("no " + ENTRY)
    if folder not in sys.path:
        sys.path.append(folder)                          # appended: a module can never shadow a core module
    tools = os.path.join(folder, "tools")
    mod_name = "gsvr_plugin_" + name
    spec = importlib.util.spec_from_file_location(mod_name, entry)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    snapshot = (list(_games), dict(_strings), dict(_worlds), list(_menu), {k: list(v) for k, v in _hooks.items()}, list(_converters), list(_conv_dirs))
    try:
        spec.loader.exec_module(mod)
        mod.register(PluginAPI(name, folder))
    except BaseException:
        _games[:], _menu[:], _converters[:], _conv_dirs[:] = snapshot[0], snapshot[3], snapshot[5], snapshot[6]       # a half-registered module leaves nothing behind
        _strings.clear(); _strings.update(snapshot[1])
        _worlds.clear(); _worlds.update(snapshot[2])
        _hooks.clear(); _hooks.update(snapshot[4])
        sys.modules.pop(mod_name, None)
        raise
    return tools


def load_all(dirs=None, force=False):
    """load every module once (idempotent). -> list of loaded module names. Never raises."""
    global _loaded
    if _loaded and not force:
        return list(LOADED)
    if force:
        reset()
    _loaded = True
    builtin = dirs is None
    dirs = search_dirs() if dirs is None else [os.path.abspath(d) for d in dirs]
    SEARCHED[:] = dirs
    for name, folder, manifest in discover(dirs):
        try:
            _load_one(name, folder, manifest)
            LOADED.append(name)
        except BaseException as e:                       # noqa: BLE001 - a broken module must never stop the app
            if isinstance(e, KeyboardInterrupt):
                raise
            SKIPPED.append((name, "%s: %s" % (type(e).__name__, e)))
    if builtin:
        for name in BUILTIN_GAMES:
            try:
                PluginAPI(name).register_game(importlib.import_module(name))          # not listed in LOADED (that list is the private modules)
            except BaseException as e:                   # noqa: BLE001 - a broken built-in game never stops the app
                if isinstance(e, KeyboardInterrupt):
                    raise
                SKIPPED.append((name, "%s: %s" % (type(e).__name__, e)))
    return list(LOADED)


def reset():
    global _loaded
    for n in LOADED:
        sys.modules.pop("gsvr_plugin_" + n, None)
    _games.clear(); _strings.clear(); _worlds.clear(); _menu.clear(); _hooks.clear(); _converters.clear(); _conv_dirs.clear()
    LOADED.clear(); SKIPPED.clear(); SEARCHED.clear()
    _loaded = False


# ---------------------------------------------------------------------------------------------- registry accessors
def _ensure():
    """every accessor loads the modules once (a guard hook must never be silently skipped because nobody called load_all yet)"""
    if not _loaded:
        load_all()


def games():
    _ensure()
    return list(_games)


def strings():
    _ensure()
    return dict(_strings)


def worlds():
    _ensure()
    return dict(_worlds)


def menu_entries():
    _ensure()
    return list(_menu)


def converters():
    _ensure()
    return tuple(_converters)


def converter_dirs():
    """folders of module converter scripts (<module>/tools) that `--run-converter` may run from"""
    _ensure()
    return tuple(_conv_dirs)


def game(mod):
    _ensure()
    for g in _games:
        if g.MOD == mod:
            return g
    return None


def game_of(spec):
    """the game that owns a `models=` spec (`<mod>.<rest>`) or None"""
    _ensure()
    for g in _games:
        f = getattr(g, "owns", None)
        if f is not None:
            try:
                if f(spec):
                    return g
            except Exception:                            # noqa: BLE001
                pass
        elif (spec or "").split(".", 1)[0].split("/", 1)[0].lower() == g.MOD:
            return g
    return None


def mod_of(spec):
    """the mod id of a `models=` spec: a plug-in game's id, else the text before the first dot"""
    g = game_of(spec)
    return g.MOD if g is not None else (spec or "").split(".", 1)[0].lower()


def settings_defaults():
    _ensure()
    out = {}
    for g in _games:
        out.update(getattr(g, "SETTINGS", None) or {})
    return out


def call_game(g, name, *a, default=None, **kw):
    f = getattr(g, name, None)
    if f is None:
        return default
    return f(*a, **kw)


def each_game(name, *a, **kw):
    """call `name` on every game that has it; a failing plug-in is logged to stderr and skipped. -> [(game, result)]"""
    _ensure()
    out = []
    for g in _games:
        f = getattr(g, name, None)
        if f is None:
            continue
        try:
            out.append((g, f(*a, **kw)))
        except Exception as e:                           # noqa: BLE001
            print("[plugins] %s.%s failed: %s: %s" % (g.MOD, name, type(e).__name__, e), file=sys.stderr, flush=True)
    return out


# hooks
def first(name, *a, **kw):
    _ensure()
    for fn in _hooks.get(name, ()):
        r = fn(*a, **kw)
        if r is not None:
            return r
    return None


def call(name, *a, **kw):
    _ensure()
    return [fn(*a, **kw) for fn in _hooks.get(name, ())]


def apply(name, value, *a, **kw):
    _ensure()
    for fn in _hooks.get(name, ()):
        value = fn(value, *a, **kw)
    return value


def has_hook(name):
    _ensure()
    return bool(_hooks.get(name))
