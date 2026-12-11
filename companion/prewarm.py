"""Hub portal prewarm (`prewarm=<game>`): the spawn-area packs of a game, built + kept hot in RAM.

A player in the GSVR hub world walks up to a game portal (GsvrHubPrewarm: within ~4 m for > 1 s). The hub then writes ONE
`[GSVR-REQ] prewarm=<game>` line (companion links: 1 request / 5 s, one per game, max 1 pending). This module makes sure the
packs a first join of that game needs are on disk - converted from the player's OWN install, in the normal pack cache - and
reads them into memory (`Hot`), so the target world's first `/pack/current.bin` is a cache hit served from RAM. It never
changes the `current` / `next` slots and never downloads anything to VRChat; the only output is the log line
    [prewarm] <game> ready <N> MB in <T> s
(status.json "prewarm": state / game / req / maps / size / seconds / hot).

Which packs: the game's last-played map (`<cache>/lastplayed.json`, written whenever a `map=` pack was served), else the game's
start map (valve c1a0, cstrike de_dust2, war3 __glue, plug-in games: their SPAWN_MAP), else the first map of the index. ROSE warms the
first-contact ROSE packs (login / avatar) through rosebuild.py; a game this companion has no route for answers `error`.
"""

import cacheguard
from cacheguard import open_cache as open
import json, os, threading, time

import plugins, steam, war3

SPAWN = {"valve": "c1a0", "cstrike": "de_dust2", "war3": "__glue"}   # start / spawn-area map per game (plug-in games add theirs: plugins.py SPAWN_MAP)
ROSE_FIRST = ("login", "avatar")                 # ROSE first join: the lobby, then the avatar picker (rosebuild.py)
ROSE_WAIT_S = 120                                # longest prewarm wait for a ROSE first-contact pack
MAX_HOT = 256 << 20                              # RAM kept for prewarmed packs (one VRChat pack is <= 100 MB)
LAST_FILE = "lastplayed.json"

_last_lock = threading.Lock()                    # lastplayed.json is written by the map worker / read by the prewarm worker


def new_slot():
    return {"state": "idle", "game": None, "req": None, "maps": [], "size": 0, "seconds": None, "error": None, "hot": 0}


def public(slot):
    """status.json "prewarm" (no filesystem path ever leaves the process)."""
    return {k: v for k, v in slot.items() if k != "path"}


# ── last-played map per game (default/last-played for a world hello + the hub portals) ───────────────────────────────
def last_path(cache_dir):
    return os.path.join(cache_dir, LAST_FILE)


def load_last(cache_dir):
    """{mod: map} of the last served map per game ({} when missing / unreadable / not a JSON object)."""
    try:
        with open(last_path(cache_dir), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    return {str(k): str(v) for k, v in d.items() if isinstance(k, str) and isinstance(v, str)
            and steam.SAFE_NAME.match(k) and steam.safe_map_name(v)}


def save_last(cache_dir, mod, name):
    """Remember the map a world asked for (a later prewarm prefers it). Best effort: never fails a build."""
    mod, name = (mod or "").lower(), (name or "").lower()
    if not (steam.SAFE_NAME.match(mod) and steam.safe_map_name(name)):
        return
    with _last_lock:
        d = load_last(cache_dir)
        if d.get(mod) == name:
            return
        d[mod] = name
        try:
            os.makedirs(cache_dir, exist_ok=True)
            tmp = last_path(cache_dir) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(d, fh, sort_keys=True)
            os.replace(tmp, last_path(cache_dir))
        except OSError:
            pass


def spawn_maps(index, cache_dir, game):
    """[(mod, map)] spawn-area map packs of game: last-played map, else the start map, else the first indexed map ([] = none)."""
    ent = (index or {}).get(game)
    if not ent:
        return []
    maps = ent.get("maps") or {}
    cand = []
    last = load_last(cache_dir).get(game)
    if last:
        cand.append(last)
    start = SPAWN.get(game) or getattr(plugins.game(game), "SPAWN_MAP", None)
    if start:
        cand.append(start)
    for n in cand:
        if n in maps:
            return [(game, n)]
    names = sorted(maps)
    return [(game, names[0])] if names else []


# ── hot cache (packs in RAM; served by the HTTP route without a disk read) ──────────────────────────────────────────
class Hot:
    """Bounded path -> bytes cache (oldest inserted are dropped first). All calls happen under State.lock."""

    def __init__(self, max_bytes=MAX_HOT):
        self.max = max_bytes
        self.data = {}
        self.order = []
        self.bytes = 0

    def get(self, path):
        return self.data.get(path) if path else None

    def put(self, path, data):
        """-> bytes now held for path (0 = too big / nothing)."""
        if not path or not data or len(data) > self.max:
            return 0
        old = self.data.get(path)
        if old is not None:
            self.order.remove(path)
            self.bytes -= len(old)
        while self.order and self.bytes + len(data) > self.max:
            drop = self.order.pop(0)
            self.bytes -= len(self.data.pop(drop, b""))
        self.data[path] = data
        self.order.append(path)
        self.bytes += len(data)
        return len(data)

    def drop(self, path):
        old = self.data.pop(path, None)
        if old is not None:
            self.order.remove(path)
            self.bytes -= len(old)


def keep_hot(state, path):
    """Read a finished pack into the hot cache (I/O outside the state lock). -> bytes held (0 = not cached)."""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return 0
    with state.lock:
        return state.hot.put(path, data)


# ── the build (one prewarm request; runs in its own thread) ─────────────────────────────────────────────────────────
def _build_map(state, mod, name, log=print):
    """The same build the map worker does for mod/name (plug-in games: their own map converter; war3: version + glue)."""
    with state.lock:
        e = state.index.get(mod)
        m = e["maps"].get(name) if e and e.get("maps") else None
    if m is None:
        own = state.ownership.get(mod)
        raise RuntimeError(f"map '{mod}/{name}' not found" + (f" ({own.get('reason')})" if own else " (unknown game)"))
    if mod == war3.MOD and "versions" in m:
        if state.w3conv is None and not state.args.prebuilt_dir:
            raise RuntimeError("Warcraft III converter not available")
        path, root, v = war3.pick(m, None)
        conv = state.w3conv or state.conv
        return conv.build(state.args.cache_dir, mod, name + "@" + v, path, root, root, log=log)
    xg = plugins.game(mod)
    xconv = plugins.call_game(xg, "map_conv", state) if xg is not None else None
    if xg is not None and xconv is None and not state.args.prebuilt_dir:
        raise RuntimeError("%s map converter not available" % mod)
    conv = xconv if xconv is not None else state.conv
    mod_dir = os.path.join(e["game_root"], m["dir"])
    return conv.build(state.args.cache_dir, mod, name, m["path"], e["game_root"], mod_dir, log=log)


def _run_rose(state):
    """First-contact ROSE packs through rosebuild.py -> {"maps": [...], "size": bytes}; raises RuntimeError."""
    rb = state.rosebuild
    try:
        names = [n for n in ROSE_FIRST if n in rb.packs()]
        usable = rb.usable()
    except Exception as ex:                     # noqa: BLE001 - a broken ROSE layer must not break the companion
        raise RuntimeError(f"ROSE: {ex}")
    if not names:
        raise RuntimeError("ROSE: no first-contact packs in this converter")
    if not usable:
        raise RuntimeError("ROSE install not set (set it in the companion)")
    end = time.monotonic() + ROSE_WAIT_S
    got, busy = {}, True
    while True:
        busy = False
        for n in names:
            r = rb.request(n)
            if r.get("state") == "ready":
                got[n] = int(r.get("size") or 0)
            elif r.get("state") == "error":
                raise RuntimeError(f"ROSE {n}: {r.get('error')}")
            else:
                busy = True
        if not busy:
            break
        if time.monotonic() >= end:
            raise RuntimeError("ROSE first-contact packs still building (try again later)")
        time.sleep(0.5)
    return {"maps": ["rose/" + n for n in names], "size": sum(got.values())}


def _wait_slot(state, spec, timeout=300.0):
    """A world's own map request may build spec at the same time (e.g. a lobby map is requested right after hello). Wait for
    that build instead of running the same converter output path twice; the pack then comes from the cache."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        with state.lock:
            pending = any(j is not None and j[0] == spec for j in state.jobs.values())
            building = any(d.get("map") == spec and d.get("state") in ("building", "queued", "fetching")
                           for d in state.slots.values())
        if not (pending or building):
            return
        time.sleep(0.25)


def run_job(state, job, log=print):
    """Worker step for one `prewarm=<game>` request (never touches the current / next slots)."""
    game, req = job
    game = (game or "").lower()[:16]
    t0 = time.monotonic()
    with state.lock:
        state.warm.update(state="building", game=game, req=req, maps=[], size=0, seconds=None, error=None, hot=state.hot.bytes)
        state.seq += 1
    try:
        if not steam.SAFE_NAME.match(game):
            raise RuntimeError(f"bad game id '{game}'")
        if game == "rose":                                   # ROSE packs are built by rosebuild.py, not from the map index
            r = _run_rose(state)
            maps, total = r["maps"], r["size"]
        else:
            with state.lock:
                own = state.ownership.get(game)
                allowed = bool(own and own.get("allowed"))
            if not allowed:
                raise RuntimeError(f"game '{game}' not allowed" + (f" ({own.get('reason')})" if own else " (unknown game)"))
            with state.lock:
                index = state.index
            specs = spawn_maps(index, state.args.cache_dir, game)
            if not specs:
                raise RuntimeError(f"game '{game}' has no spawn-area map")
            maps, total = [], 0
            for mod, name in specs:
                _wait_slot(state, mod + "/" + name)
                b = _build_map(state, mod, name, log)
                maps.append(mod + "/" + name)
                total += b["size"]
                keep_hot(state, b["path"])
        secs = round(time.monotonic() - t0, 1)
        with state.lock:
            state.warm.update(state="ready", maps=maps, size=total, seconds=secs, hot=state.hot.bytes)
            state.seq += 1
        log(f"[prewarm] {game} ready {total / 1048576:.1f} MB in {secs:.1f} s")
    except Exception as ex:                     # noqa: BLE001 - surface any failure in status + log
        with state.lock:
            state.warm.update(state="error", error=str(ex)[:300], size=0, seconds=None, hot=state.hot.bytes)
            state.seq += 1
        log(f"[prewarm] {game} failed: {ex}")
