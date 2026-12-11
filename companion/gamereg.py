"""GAME REGISTRY: the one list of games the companion supports. The Worlds, Games and Status tabs are all drawn from it, so a game
cannot exist in one tab and be missing from another (test_gamereg.py checks every entry against all three).

A descriptor says WHAT a game is (name, which install ids / mods / progress rows / world belong to it) and HOW its parts are called
(item label keys). The numbers themselves are never kept here: counts come from gameprogress.py (the real cache folder + the install's
catalogue), the build jobs from status.json "build", requests from the world's slots. Pure stdlib, no Tk, no network, no game data.

  view(st, games, memory) -> [GameView dict]  one uniform row per registry game (Status tab + the Games tab's conversion box)
  worlds_of()              the list of worlds the Worlds tab draws (firstrun.world_rows)

Generic part (descriptor + uniform view + universal check) is mirrored in gsvr-frameworks common/companion-game-registry.
Labels are i18n keys (gr.item.*), never game names: a Lethal Company scene is "scene", a NFSU2 car is "car", an HL weapon pack is
"weapon / player models" only for the games that really build those.
"""
import re

REV = 1

# item label keys (i18n): the generic kinds of a thing the companion builds
ITEM_MAP, ITEM_CAR, ITEM_TRACK, ITEM_TILE, ITEM_ROOM = "gr.item.map", "gr.item.car", "gr.item.track", "gr.item.tile", "gr.item.room"
ITEM_ZONE, ITEM_SCENE, ITEM_SOUND, ITEM_HOLO, ITEM_PACK = "gr.item.zone", "gr.item.scene", "gr.item.sound", "gr.item.holo", "gr.item.pack"
ITEM_HLMODELS, ITEM_WEAPONS = "gr.item.hlmodels", "gr.item.weapons"

HL_MODS = ("valve", "gearbox", "bshift", "svencoop", "ricochet", "dmc", "tfc", "dod")
CS_MODS = ("cstrike", "czero")

PRECONVERT_PLAN = "plan"                  # preconvert.plan() creates one background job per pack (the default)
PRECONVERT_MANAGER = "manager"            # the game's own manager prebuilds every pack on detection (ROSE / RO); same holds / rows
PRECONVERT_UNCONVERTIBLE = "unconvertible"  # nothing can be prebuilt from the install; `preconvert_reason` says why (audit)


class Game:
    """descriptor. id = the registry id (also the status.json game_progress row id unless `progress` says otherwise)."""

    def __init__(self, id, name, mods=(), installs=(), world=None, progress=(), parts=None, on_demand=False, labels=None,
                 name_labels=None, default_label=ITEM_PACK, cache_prefixes=(), unity=None, preconvert=PRECONVERT_PLAN,
                 preconvert_reason=""):
        self.id, self.name = id, name
        self.mods = tuple(mods)                      # spec / build-job base ids that belong to this game ("cstrike", "nfsu2", "unity.cloverpit" ...)
        self.installs = tuple(installs)              # ids in status.json "games" (the GAME-FOLDERS list) that mean "this game is installed"
        self.world = world                           # key of the world (worlds.WORLDS / EXTRA_WORLDS); None = resolved by worlds.world_for_game
        self.progress = tuple(progress) or (id,)      # game_progress row ids this game reads
        self.parts = tuple(parts) if parts else None   # only these part keys of the progress row (HL family vs CS share the "hl" row)
        self.on_demand = on_demand                   # packs are built when the world asks; no backlog, no completion ETA
        self.labels = dict(labels or {})             # build job kind ("map", "models", "hologram") -> item label key
        self.name_labels = dict(name_labels or {})   # job name prefix ("car", "track" ...) -> item label key (wins over `labels`)
        self.default_label = default_label
        self.cache_prefixes = tuple(cache_prefixes)  # cache file name prefixes whose sizes count as this game's cache
        self.unity = unity                           # unity.<game> id of a Unity game
        self.preconvert = preconvert                 # plan | manager | unconvertible (the universal pre-convert contract)
        self.preconvert_reason = preconvert_reason   # why an unconvertible game cannot be prebuilt (audit / test)


REGISTRY = (
    Game("rose", "ROSE Online", mods=("rose",), installs=("rose",), world="rose", labels={"map": ITEM_ZONE, "models": ITEM_ZONE},
         default_label=ITEM_ZONE, cache_prefixes=("rose/rose__",), preconvert=PRECONVERT_MANAGER),
    Game("ro", "Ragnarok Online", mods=("ro",), installs=("ro",), world="ro", labels={"map": ITEM_MAP, "models": ITEM_MAP},
         default_label=ITEM_MAP, cache_prefixes=("ro/ro__",), preconvert=PRECONVERT_MANAGER),
    Game("hl", "Half-Life / GoldSrc", mods=HL_MODS, installs=HL_MODS, world="hl", progress=("hl",), parts=HL_MODS, on_demand=False,
         labels={"map": ITEM_MAP, "models": ITEM_HLMODELS, "hologram": ITEM_HOLO}, default_label=ITEM_MAP,
         cache_prefixes=tuple(p + m + "-" for m in HL_MODS for p in ("", "models-", "holo-"))),
    Game("cs", "Counter-Strike 1.6", mods=CS_MODS, installs=CS_MODS, world="cs", progress=("hl",), parts=CS_MODS, on_demand=False,
         labels={"map": ITEM_MAP, "models": ITEM_HLMODELS, "hologram": ITEM_HOLO}, default_label=ITEM_MAP,
         cache_prefixes=tuple(p + m + "-" for m in CS_MODS for p in ("", "models-", "holo-"))),
    Game("war3", "Warcraft III", mods=("war3",), installs=("war3",), world="war3", on_demand=False,
         labels={"war3": ITEM_MAP, "map": ITEM_MAP}, default_label=ITEM_MAP, cache_prefixes=("war3-",)),
    Game("nfsu2", "Need for Speed Underground 2", mods=("nfsu2",), installs=("nfsu2",), world="nfsu2",
         labels={"models": ITEM_PACK},
         name_labels={"car": ITEM_CAR, "tune": ITEM_CAR, "track": ITEM_TRACK, "tile": ITEM_TILE, "room": ITEM_ROOM, "sound": ITEM_SOUND,
                      "music": ITEM_SOUND, "city": ITEM_TILE},
         cache_prefixes=("nfsu2-",)),
    Game("unity.cloverpit", "CloverPit", mods=("unity.cloverpit",), installs=("unity",), world="cloverpit", progress=("unity.cloverpit",),
         labels={"models": ITEM_SCENE}, default_label=ITEM_SCENE, unity="cloverpit",
         cache_prefixes=("unity-cloverpit-", "unity2-cloverpit-")),
    Game("unity.lethal", "Lethal Company", mods=("unity.lethal",), installs=("unity",), world="labs", progress=("unity.lethal",),
         labels={"models": ITEM_SCENE}, default_label=ITEM_SCENE, unity="lethal",
         cache_prefixes=("unity-lethal-", "unity2-lethal-")),
    Game("ut2004", "Unreal Tournament 2004", mods=("ut2004",), installs=("ut2004",), world="ut2004", on_demand=False,
         labels={"models": ITEM_MAP, "map": ITEM_MAP}, default_label=ITEM_MAP, cache_prefixes=("ut2004-",)),
)

# worlds that have no row in worlds.WORLDS (adding them there would change logwatch / scheduler rules that key on worlds.WORLDS)
# key -> (world id or "" = no world published yet, English name, game ids that unlock it, private test world)
EXTRA_WORLDS = {
    "cloverpit": ("wrld_b2a53dbe-e895-4ea4-a837-8f0c9c3cd89e", "GSVR - CloverPit (private test)", ("cloverpit",), True),
    "nfsu2": ("", "GSVR - Need for Speed Underground 2 (no world yet)", ("nfsu2",), True),
}


def games():
    """Built-in descriptors plus installed plug-in descriptors, in display order."""
    import plugins
    return plugins.apply("registry.games", list(REGISTRY))


def ids():
    return [g.id for g in games()]


def get(gid):
    for g in games():
        if g.id == gid:
            return g
    return None


def world_key(game):
    """the world key of a registry game: its own, else worlds.world_for_game of one of its install ids (plug-in worlds), else None"""
    import worlds
    for i in game.installs + game.mods + ((game.unity,) if game.unity else ()):
        k = worlds.world_for_game(i)                      # a world already registered in worlds.WORLDS (also plug-in worlds) wins
        if k:
            return k
    return game.world


def game_of_spec(spec):
    """request / build-job spec ('cstrike/de_dust2', 'unity.cloverpit.main', 'nfsu2.car.350z', 'valve', 'rose') -> registry id or None"""
    s = str(spec or "").strip().lower()
    if not s:
        return None
    base = re.split(r"[/@]", s, 1)[0]
    for g in games():
        for m in g.mods:
            if base == m or base.startswith(m + "."):
                return g.id
    first = base.split(".", 1)[0]
    for g in games():
        if first in g.mods:
            return g.id
    return None


def label_key(game, job):
    """item label key of one status.json "build" job ({kind, mod, name}) for this game - never another game's wording"""
    name = str((job or {}).get("name") or "").strip().lower()
    first = re.split(r"[\s.]", name, 1)[0] if name else ""
    if first in game.name_labels:
        return game.name_labels[first]
    return game.labels.get((job or {}).get("kind"), game.default_label)


def jobs_of(game, st):
    """status.json "build" jobs that belong to this game"""
    out = []
    for j in (st or {}).get("build") or ():
        if not isinstance(j, dict):
            continue
        if game_of_spec(j.get("mod")) == game.id or (j.get("kind") == "war3" and game.id == "war3"):
            out.append(j)
    return out


# ---------------------------------------------------------------------------------------------------- last request memory
import requestids


def note_requests(memory, st, now):
    """remember the world's latest request per game (GUI side, from the slots status.json carries). memory: {game id: {...}}"""
    if not isinstance(st, dict):
        return memory
    cands = []
    m = st.get("map")
    if m and st.get("state") not in (None, "idle"):
        cands.append((str(m), "map", st.get("state"), st.get("size"), st.get("seconds"), st.get("error"), st.get("req")))
    for slot, kind, key in (("models", "models", "mod"), ("holo", "hologram", "mod"), ("next", "map", "map")):
        d = st.get(slot)
        if isinstance(d, dict) and d.get("state") not in (None, "idle"):
            cands.append((str(d.get(key) or ""), kind, d.get("state"), d.get("size"), d.get("seconds"), d.get("error"), d.get("req")))
    for slot, gid in (("rose", "rose"), ("ro", "ro")):
        d = st.get(slot)
        if isinstance(d, dict) and d.get("state") not in (None, "idle") and d.get("name"):
            cands.append((gid + "/" + str(d.get("name")), "map", d.get("state"), d.get("size"), d.get("seconds"), d.get("error"), d.get("req")))
    for spec, kind, state, size, secs, err, req in cands:
        gid = game_of_spec(spec)
        if gid is None:
            continue
        g = get(gid)
        cur = memory.get(gid)
        name = spec.split("/", 1)[1] if "/" in spec else spec
        rec = {"name": name, "kind": kind, "state": state, "size": size or 0, "seconds": secs, "error": err or "", "req": req, "t": now,
               "label": label_key(g, {"kind": kind, "name": name}), "spec": spec}
        records = memory.setdefault("_requests", {})
        records[requestids.storage_key(kind, spec, req)] = rec
        while len(records) > 128:
            del records[min(records, key=lambda key: records[key].get("t", 0))]
        if cur is None or (cur.get("kind"), cur.get("name"), cur.get("req"), cur.get("state"), cur.get("error")) != (kind, rec["name"], req, rec["state"], rec["error"]):
            memory[gid] = rec
        else:
            cur["t"] = now
    return memory


MEMORY_FILE = "last_requests.json"


def load_memory(cache_dir):
    """last world request per game, kept across GUI restarts in <cache>/last_requests.json ({} when missing / unreadable)"""
    import json
    import os
    try:
        with open(os.path.join(cache_dir, MEMORY_FILE), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    if isinstance(d.get("_requests"), dict):
        out["_requests"] = {k: v for k, v in d["_requests"].items() if isinstance(v, dict)}
    for gid, r in d.items():
        if get(gid) is not None and isinstance(r, dict) and r.get("name"):
            out[gid] = {k: r.get(k) for k in ("name", "kind", "state", "size", "seconds", "error", "req", "t", "label")}
            out[gid]["label"] = label_key(get(gid), {"kind": r.get("kind"), "name": r.get("name")})
    return out


def save_memory(cache_dir, memory):
    """atomic write; a failure is silent (the memory is a convenience, never a reason to break the GUI)"""
    import json
    import os
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = os.path.join(cache_dir, MEMORY_FILE + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({g: {k: v for k, v in r.items() if k != "req" or isinstance(v, (str, int))} for g, r in memory.items()}, fh)
        os.replace(tmp, os.path.join(cache_dir, MEMORY_FILE))
        return True
    except (OSError, TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------------------------------- installs
def install_of(game, st, local_games=None):
    """-> (found, root). `games` = status.json "games" (or the GUI's local view when the companion does not run)."""
    games = list((st or {}).get("games") or []) or list(local_games or [])
    root = ""
    for e in games:
        if not isinstance(e, dict) or e.get("id") not in game.installs:
            continue
        ok = bool(e.get("found"))
        if ok and game.unity and isinstance(e.get("unity_games"), list) and game.unity not in e["unity_games"]:
            ok = False                                   # the Unity entry lists which of its games are installed
        if ok:
            roots = e.get("unity_roots") if isinstance(e.get("unity_roots"), dict) else {}
            return True, (roots.get(game.unity) if game.unity else None) or e.get("root") or ""     # Lethal Company shows ITS folder, not the first Unity game's
        root = root or e.get("root") or ""
    if game.id in ("rose", "ro"):
        rb = (st or {}).get(game.id + "_build")
        if isinstance(rb, dict) and rb.get("install_ok"):
            return True, rb.get("install") or ""
    gp = ((st or {}).get("game_progress") or {})
    prog = progress_of(game, gp)
    if prog is not None and (prog["total"] or prog["parts"]):
        return True, root                                 # the progress model only has a catalogue for an installed game (maps / scenes / zones)
    return False, root


# ---------------------------------------------------------------------------------------------------- the uniform view
def progress_of(game, gp):
    """merge the game_progress row(s) of this game -> {ready, total, parts, ...} or None (no row / no catalogue of this game)"""
    rows = [(gp.get("games") or {}).get(p) for p in game.progress] if isinstance(gp, dict) else []
    rows = [r for r in rows if isinstance(r, dict)]
    if not rows:
        return None
    r = rows[0]
    parts = r.get("parts") if isinstance(r.get("parts"), dict) else {}
    if game.parts is not None:
        parts = {k: v for k, v in parts.items() if k in game.parts}
        if not parts:
            return None                                   # the shared HL row has no catalogue of this game's mods
    ready = total = 0
    if game.parts is not None:
        for v in parts.values():
            try:
                ready += int(v[0])
                total += int(v[1])
            except (TypeError, ValueError, IndexError):
                continue
    else:
        ready, total = int(r.get("ready") or 0), int(r.get("total") or 0)
    failed = [f for f in (r.get("failed_items") or ()) if isinstance(f, dict)]
    if game.parts is not None:
        failed = [f for f in failed if any(str(f.get("name", "")).startswith(m + "/") for m in game.parts)]
    byts = r.get("bytes_by_part") or {}
    size = sum(int(byts.get(k) or 0) for k in parts) if (game.parts is not None and byts) else int(r.get("bytes") or 0)
    return {"ready": ready, "total": total, "parts": parts, "ondemand_parts": r.get("ondemand_parts") or {}, "bytes": size,
            "failed_items": failed, "state": r.get("state") or "", "eta_s": r.get("eta_s", -1), "on_demand": bool(r.get("on_demand")) or game.on_demand,
            "paused": bool(r.get("paused")), "hold": r.get("hold") or ""}


def view(st, local_games=None, memory=None, running=True):
    """-> one dict per registry game, in registry order:
    {id, name, found, root, world, state, ready, total, bytes, parts, ondemand_parts, on_demand, building: [{label, name, pct, eta_s}],
     last, error, failed_n, eta_s}
    state: notfound | stopped (companion off) | paused | building | waiting_world | waiting | ready | on_demand | idle.
    eta_s is only >= 0 while state == "building" and a converter reports it; nothing else ever shows a remaining time."""
    gp = (st or {}).get("game_progress") if isinstance(st, dict) else None
    out = []
    for g in games():
        found, root = install_of(g, st, local_games)
        prog = progress_of(g, gp) if found else None
        jobs = jobs_of(g, st) if (running and st) else []
        building = []
        for j in jobs:
            try:
                pct = max(0, min(100, int(j.get("pct", 0))))
            except (TypeError, ValueError):
                pct = 0
            eta = j.get("eta_s")
            building.append({"label": label_key(g, j), "name": str(j.get("name") or j.get("mod") or "?"), "pct": pct,
                             "eta_s": eta if isinstance(eta, (int, float)) and eta >= 0 else -1})
        v = {"id": g.id, "name": g.name, "found": found, "root": root, "world": world_key(g), "ready": 0, "total": 0, "bytes": 0,
             "parts": {}, "ondemand_parts": {}, "on_demand": g.on_demand, "building": building, "eta_s": -1, "hold": "",
             "last": (memory or {}).get(g.id), "error": "", "failed_n": 0, "failed_items": []}
        if prog is not None:
            v.update(ready=prog["ready"], total=prog["total"], bytes=prog["bytes"], parts=prog["parts"], ondemand_parts=prog["ondemand_parts"],
                     on_demand=prog["on_demand"], failed_n=len(prog["failed_items"]), failed_items=prog["failed_items"],
                     hold=prog["hold"])
            if prog["failed_items"]:
                f = prog["failed_items"][-1]
                v["error"] = "%s: %s" % (f.get("name") or "?", f.get("reason") or "?")
        state = prog["state"] if prog else ""
        if not found:
            state = "notfound"
        elif not running or not st:
            state = "stopped"
        elif prog is not None and prog["paused"]:
            state = "paused"
        elif building:
            state = "building"                            # a job is really running in the tracker
        elif state == "building":
            state = "idle"                                # the model said building but no job runs: never claim work that is not happening
        elif not state:
            state = "on_demand" if v["on_demand"] else "idle"
        if state == "building":
            etas = [b["eta_s"] for b in building]
            v["eta_s"] = max(etas) if etas and all(e >= 0 for e in etas) else -1
        v["state"] = state
        out.append(v)
    return out


def worlds_of():
    """-> [(key, world id, English name, game ids, private)] every world the Worlds tab lists: worlds.WORLD_ORDER (public rows, then plug-in
    worlds) first, then the other worlds.WORLDS rows (labs / ut2004: private test worlds), then EXTRA_WORLDS."""
    import worlds
    out, seen = [], set()
    for k in worlds.WORLD_ORDER:
        wid, name, gids = worlds.WORLDS[k]
        out.append((k, wid, name, tuple(gids), False))
        seen.add(k)
    for k, (wid, name, gids) in worlds.WORLDS.items():
        if k not in seen:
            out.append((k, wid, name, tuple(gids), True))
            seen.add(k)
    covered = {g for _k, _w, _n, gids, _p in out for g in gids}
    import plugins
    extra = plugins.apply("registry.worlds", {})
    for k, (wid, name, gids, private) in {**EXTRA_WORLDS, **extra}.items():
        if k not in seen and not (k in extra and set(gids) & covered):
            out.append((k, wid, name, tuple(gids), private))
    return out


def games_of_world(key):
    """registry games that unlock the world `key`"""
    gids = ()
    for k, _wid, _n, g, _p in worlds_of():
        if k == key:
            gids = g
    return [g for g in games() if world_key(g) == key or g.id in gids or g.unity in gids or any(i in gids for i in g.installs)]
