"""PRE-CONVERT: as soon as the companion finds a game (and at every start for games already found) every pack a world can request is built in
the background, so nobody waits for a conversion inside VRChat. Planning + scheduling here (no threads); Unity catalogues use directory listings and cached BuildSettings. The
companion's worker (State.preconvert_worker) runs the jobs through the builders that already serve world requests, so cache file names /
keys / formats stay exactly as they are and existing caches are reused (a job whose pack is in the cache is skipped).

  plan(index, ...)          -> [Job]  every map / scene / room / car / model pack of the installed games (the registry decides the games)
  Scheduler.next(...)       -> the next Job to build, or None (+ why): one at a time, game order = the player's order (Spiele tab),
                              a paused game is skipped, < MIN_FREE_BYTES free disk pauses everything, a live world request goes first
  expected_bytes(...)       current-version cached bytes + the remaining items of each progress category at that category's average size

The estimate is computed per category (a progress-row part such as "tracks" / "cars" / "maps" / "scenes", or a job kind / name prefix
such as car / tune / track / tile / room / map / scene). Both the done count and the bytes of a category come from the SAME set of
CURRENT-version packs: .tmp / .prezfix / .old / .part leftovers and packs of older converter versions are ignored. The category totals
are the ready / total pairs of the progress row the GUI shows, so "102/298" and the expected size describe the same work. A category
without a finished pack uses its documented default (DEFAULT_BYTES below). The result is never below the current bytes and a generous
sanity bound (6 x current bytes / max(done fraction, 0.05)) stops one odd category from producing an absurd total.

ROSE / RO and the NFSU2 garage cars / tracks / city tiles are built by their own managers (rosebuild, nfsprebuild). Those managers
start their background queue on detection (rosebuild.set_install(prebuild=True), nfsprebuild on the found install), keep the same
hold rules and report the same progress rows, so plan() does not duplicate their jobs. The registry says which games are covered
that way (gamereg.Game.preconvert == "manager").

Parallelism (2026-12-07): every background build of every game shares ONE pool of N =
min(scheduler worker limit, 4) converters (preconvert.background_workers; 1 while a VR world runs / play= heartbeat, 2
on a machine under 16 GB RAM). The player's game order is the priority, but slots are dealt fairly (one pack per game
first), so a lower game starts as soon as a slot is free instead of waiting behind the whole Half-Life queue. The NFS
garage / track / tile managers start their builds through buildsched too and therefore use the same pool. A live world
request always goes first (the central scheduler pauses background converters for it, nothing is lost).
"""
import json
import os
import re
import time

import buildsched
import gameprogress as gp
import gamereg
import steam

MIN_FREE_BYTES = 10 << 30          # below this free space on the cache drive nothing new is converted (clear message instead)
RETRY_S = 1800.0                   # a failed job is tried again after this long (until it is given up, see GiveUp)
GIVEUP_AFTER = 2                   # failures of the same pack with the same converter version before the background stops retrying it
GIVEUP_FILE = "preconvert_giveup.json"
GIVEUP_TEXT = "failed (converter error)"

# Documented fallback size of ONE item of a category, used only until that category has a finished pack of its own. The keys are both
# the progress-row part names (cars / tracks / tiles / rooms / maps / zones / scenes) and the job / name-prefix kinds the builders use
# (car / tune / track / tile / room / map / scene / spec / models / sound / music / city). The values follow the real converter output
# (NFSU2 tracks ~41 MB, tiles ~5 MB, cars ~2 MB; a GoldSrc map ~25 MB; a Unity scene ~100 MB).
DEFAULT_BYTES = {
    "map": 25 << 20, "maps": 25 << 20, "spec": 10 << 20, "models": 30 << 20, "scene": 100 << 20, "scenes": 100 << 20,
    "car": 2 << 20, "tune": 2 << 20, "cars": 2 << 20, "cars_more": 2 << 20, "track": 41 << 20, "tracks": 41 << 20,
    "tile": 5 << 20, "tiles": 5 << 20, "city": 5 << 20, "room": 5 << 20, "rooms": 5 << 20,
    "sound": 2 << 20, "music": 2 << 20, "zone": 10 << 20, "zones": 10 << 20, "pack": 20 << 20,
}
DEFAULT_FALLBACK_BYTES = 20 << 20  # any category not named above

# half-written / backup / superseded leftovers are NEVER part of the estimate
_JUNK_SUFFIXES = (".tmp", ".prezfix", ".old", ".part", ".moving", ".failed")
_VERSION = r"[sv]-[0-9a-f]{12}(?:-[a-z0-9-]+)?"          # converter version tail (an optional zfix / format suffix may follow)
_VERSION_TAIL = re.compile(r"-(?P<ver>" + _VERSION + r")\.(?:bin|gsm|gup)$", re.I)
_UNITY_PACK = re.compile(r"^unity2?-(?P<game>[a-z0-9_]+)-(?P<item>.+)-[0-9a-f]{16}\.gup$", re.I)
_UT2004_PACK = re.compile(r"^ut2004-(?P<item>.+)-[0-9a-f]{16}-(?P<ver>" + _VERSION + r")\.gup$", re.I)
_WAR3_PACK = re.compile(r"^war3-(?P<item>.+?)(?:@v[0-9]+)?-[0-9a-f]{16}-(?P<ver>" + _VERSION + r")\.bin$", re.I)
_GENERIC_PACK = re.compile(r"^(?P<item>.+)-[0-9a-f]{16}-(?P<ver>" + _VERSION + r")\.(?:bin|gup|gsn)$", re.I)
_BOUND_LOGGED = set()                                     # one "capped" log line per game and process
BG_WORKERS_MAX = 4                 # background pool cap (comp-pool): never more than 4 builds at once, whatever the worker rule says
BG_SMALL_RAM_GB = 16.0             # total RAM below this: at most two background builds (a converter peaks around 1 GB, VRChat needs room)
BG_WORKERS = BG_WORKERS_MAX        # default slot count of Scheduler.next_many (the caller passes the live pool size)
BG_MAX_CPU_PCT = 85.0              # a busy CPU -> one background build (a live world request is never delayed)

UNITY_V2 = ("lethal",)             # games whose world asks for the v2 (DXT) pack format (models=unity.<g>.<scene>@v2)
SPAWN = {"valve": "c1a0", "cstrike": "de_dust2", "svencoop": "svencoop1", "gearbox": "of1a1", "bshift": "ba_tram1"}   # first map of a game: built first


class Job:
    """kind: map (conv.build of mod/name) | spec (models-converter spec, e.g. nfsu2.room.crib01 / ut2004.dm-gael / unity.lethal.main) |
    models (models.prewarm of a mod) | external (a game manager builds it)."""

    def __init__(self, game, kind, mod, name, spec="", external=False):
        self.game, self.kind, self.mod, self.name, self.spec, self.external = game, kind, mod, name, spec, external
        self.key = "%s|%s|%s|%s" % (game, kind, mod, name)

    def request(self):
        """the world request this job answers (what the world would otherwise make the companion build)"""
        return ("map=%s/%s" % (self.mod, self.name)) if self.kind == "map" else ("models=%s" % (self.spec or self.mod))

    def __repr__(self):
        return "Job(%s %s)" % (self.game, self.key)


def _row_game(mod):
    return "cs" if mod in gamereg.CS_MODS else "hl"


def _total_ram_gb():
    """installed RAM in GB (hostinfo; -1 / a failing read = unknown -> None)"""
    try:
        import hostinfo
        mb = float(hostinfo.HOST.public().get("ram_total_mb"))
        return mb / 1024.0 if mb >= 0 else None
    except Exception:                                   # noqa: BLE001
        return None


def background_workers(free_ram_gb=None, cpu=None, max_workers=BG_WORKERS_MAX, load_pct=None,
                       worker_limit=None, total_ram_gb=None, playing=False, vr_world=False, speed=None):
    """Size of the shared background pool: min(scheduler worker limit, BG_WORKERS_MAX = 4).

    One while a VR world runs / the play= heartbeat is valid (the world keeps absolute priority), and at most two on a
    machine with less than BG_SMALL_RAM_GB total RAM. `worker_limit` is the buildsched WorkerRule value when the caller
    has it; otherwise it is derived here from cpu / free RAM exactly like buildsched.worker_count (vrchat_running is
    handled by `playing` / `vr_world`). A busy CPU (`load_pct` above BG_MAX_CPU_PCT) or an unreadable reading falls
    back to one: the conservative answer."""
    if playing or vr_world:
        return 1
    if speed is not None:
        import convert_speed
        if convert_speed.is_level(speed):
            return convert_speed.workers(speed, cpu if cpu is not None else buildsched.cpu_count(),
                                         free_ram_gb if free_ram_gb is not None else buildsched.free_ram_gb(),
                                         total_ram_gb if total_ram_gb is not None else _total_ram_gb())
    if load_pct is not None:
        try:
            if float(load_pct) > BG_MAX_CPU_PCT:
                return 1
        except (TypeError, ValueError):
            return 1
    if worker_limit is None:
        free = free_ram_gb
        if free is None:
            try:
                import hostinfo
                mb = float(hostinfo.HOST.public().get("ram_free_mb"))
                free = mb / 1024.0 if mb >= 0 else None
            except Exception:                           # noqa: BLE001 - a failing reading = the conservative answer
                free = None
        cores = cpu
        if cores is None:
            try:
                cores = int(os.cpu_count() or 1)
            except Exception:                           # noqa: BLE001
                cores = None
        worker_limit = buildsched.worker_count(cores, free, False)
    try:
        n = max(1, min(int(worker_limit), int(max_workers)))
    except (TypeError, ValueError):
        return 1
    ram = total_ram_gb if total_ram_gb is not None else _total_ram_gb()
    if ram is not None:
        try:
            if float(ram) < BG_SMALL_RAM_GB:
                n = min(n, 2)
        except (TypeError, ValueError):
            pass
    return n


def unity_scene_catalogue(entry, cache_dir=None):
    """Installed Unity scenes in the same levelN namespace as world requests."""
    import unitygame
    out = {}
    for gid in entry.get("games") or []:
        root = (entry.get("roots") or {}).get(gid) or entry.get("game_root")
        try:
            data = unitygame.find_data_dir(root) if root else None
            out[gid] = unitygame.scene_pack_keys(
                data, unitygame.cached_build_scene_paths(data, cache_dir)) if data else []
        except Exception:                                  # noqa: BLE001 - unavailable installs retain the main fallback
            out[gid] = []
    return out


def plan(index, versions=None, models_mods=None, unity_levels=None):
    """-> [Job] in build order of the game (spawn map first). index = the companion's map index {mod: {maps, game_root, cars, rooms, games...}}."""
    index = index or {}
    import plugins
    map_mods = list(plugins.apply("registry.preconvert", ["war3"]))
    handled = set(map_mods) | set(gp._HL_MODS()) | {"nfsu2", "unity", "ut2004"}
    for g in gamereg.games():                                  # plug-in games registered as plan games are map mods even without the hook
        if g.preconvert == gamereg.PRECONVERT_PLAN:
            map_mods += [m for m in g.mods if m in index and m not in handled and m not in map_mods]
    jobs = []
    for mod in sorted(index):
        e = index[mod]
        if not isinstance(e, dict):
            continue
        if mod in gp._HL_MODS() or mod in map_mods:
            names = sorted((e.get("maps") or {}).keys())
            if mod in SPAWN and SPAWN[mod] in names:
                names.remove(SPAWN[mod])
                names.insert(0, SPAWN[mod])
            g = _row_game(mod) if mod in gp._HL_MODS() else (gamereg.game_of_spec(mod) or mod)
            jobs += [Job(g, "map", mod, n) for n in names]
            if mod in (models_mods or ()):
                jobs.append(Job(g, "models", mod, "models"))
        elif mod == "ut2004":
            jobs += [Job("ut2004", "spec", mod, n, "ut2004." + n) for n in sorted((e.get("maps") or {}).keys())]
        elif mod == "nfsu2":
            import nfsu2
            garage = set(nfsu2.GARAGE_CARS)
            for r in e.get("rooms") or []:
                jobs.append(Job("nfsu2", "spec", mod, "room " + r, "nfsu2.room." + r))
            for kind, c in nfsu2.car_jobs(e):
                jobs.append(Job("nfsu2", "spec", mod, kind + " " + c, "nfsu2." + kind + "." + c, external=c in garage))
        elif mod == "unity":
            catalogue = unity_scene_catalogue(e) if unity_levels is None else unity_levels
            for g in e.get("games") or []:
                scenes = list(catalogue.get(g) or []) or ["main"]       # EVERY scene of the install (levelN); "main" when none is listed
                for sc in scenes:
                    jobs.append(Job("unity." + g, "spec", mod, sc, "unity.%s.%s%s" % (g, sc, "@v2" if g in UNITY_V2 else "")))
    return jobs


def job_cached(job, files, versions=None):
    """is this job's pack in the cache? (the same rule the progress rows use: gameprogress.map_hit / pack_hit)"""
    ver = (versions or {}).get(job.mod) or (versions or {}).get("") or ""
    if job.kind == "map":
        return gp.map_hit(job.mod, job.name, files, ver)
    if job.mod == "nfsu2":
        kind, ident = job.name.split(" ", 1)
        return gp.pack_hit(files, "nfsu2-%s-%s-" % (kind, ident), ".gsn")
    if job.mod == "ut2004":
        return gp.map_hit("ut2004", job.name, files)
    if job.mod == "unity":
        game = job.game.split(".", 1)[1]
        cached = gp.unity_scenes_cached(files, game)
        return (job.name in cached) if job.name != "main" else bool(cached)
    return False                                                    # models packs: the models builder answers cache hits itself (cheap)


def first_error_line(err, limit=160):
    """first non empty line of an error text, home folder scrubbed (rosebuild.scrub), cut to `limit`"""
    text = str(err or "")
    line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    try:
        import rosebuild
        line = rosebuild.scrub(line)
    except Exception:                                               # noqa: BLE001 - never let the scrub break the failure path
        pass
    return line[:limit]


class GiveUp:
    """Give-up memo of the background pre-conversion (every game): GIVEUP_AFTER failures of the same pack (job key) with the same
    converter version -> the pack is "failed for that version" and the background never starts it again. It is tried again only
    when the converter version (the pack cache key version) changes or after an explicit retry (POST /game/retry). A live world
    request does not look at this memo at all (it still builds once per request). Persisted as JSON in the cache dir."""

    def __init__(self, path=None, after=GIVEUP_AFTER):
        self.path, self.after = path, max(1, int(after))
        self._d = {}                                                # job key -> {"ver", "n", "err"}
        self._load()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                self._d = {str(k): {"ver": str(v.get("ver") or ""), "n": int(v.get("n") or 0), "err": str(v.get("err") or "")}
                           for k, v in d.items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            self._d = {}

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._d, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def record(self, key, ver, err):
        """one more failure of `key` at converter version `ver` -> True when the pack is now given up"""
        ver = str(ver or "")
        e = self._d.get(key)
        if e is None or e["ver"] != ver:
            e = {"ver": ver, "n": 0, "err": ""}
        e["n"] += 1
        if e["n"] == 1 or not e["err"]:
            e["err"] = first_error_line(err)
        self._d[key] = e
        self._save()
        return e["n"] >= self.after

    def blocked(self, key, ver):
        e = self._d.get(key)
        return bool(e and e["n"] >= self.after and e["ver"] == str(ver or ""))

    def error(self, key):
        e = self._d.get(key)
        return e["err"] if e else ""

    def clear(self, key):
        if self._d.pop(key, None) is not None:
            self._save()

    def retry(self, game=None):
        """explicit retry: forget the given-up packs of one game (None = all) -> list of the released job keys"""
        keys = [k for k, e in self._d.items() if e["n"] >= self.after and (game is None or k.split("|", 1)[0] == game)]
        for k in keys:
            self._d.pop(k, None)
        if keys:
            self._save()
        return keys

    def keys(self):
        return [k for k, e in self._d.items() if e["n"] >= self.after]


class Scheduler:
    """up to two background builds at a time (preconvert.background_workers). State is only the failure cool-down and the player's
    game order; what is left is always plan() minus the cache, so a restart resumes exactly where it was."""

    def __init__(self, order=None, clock=time.monotonic, free_bytes=None, giveup=None, ver_fn=None):
        self.giveup = giveup if giveup is not None else GiveUp()
        self.ver_fn = ver_fn                                        # job -> converter version of that job's pack (None: the versions dict)
        self.order = list(order or [])
        self.clock = clock
        self.free_bytes = free_bytes or (lambda: 1 << 60)
        self.skipped = {}
        self.failed = {}                                            # job key -> time of the failure
        self.done = set()                                           # models jobs (no cache name to look up) that ran fine this session
        self.started = {}                                           # game id -> jobs started this session (fair round-robin cursor)
        self.last_reason = ""

    # ---- the player's order (Spiele tab) ----
    def set_order(self, order):
        reg = set(gamereg.ids())
        seen, out = set(), []
        for g in order or []:
            if g in reg and g not in seen:
                seen.add(g)
                out.append(g)
        self.order = out
        self.started = {}                                          # a new priority list starts a fresh fairness sweep

    def rank(self, game_id):
        """position of a game in the queue: the stored order first, games the player never placed after it (registry order = bottom)"""
        full = self.order + [g for g in gamereg.ids() if g not in self.order]
        return full.index(game_id) if game_id in full else len(full)

    def append_new(self, found_ids):
        for g in found_ids:
            if g not in self.order:
                self.order.append(g)                                # a newly detected game goes to the bottom

    def done_job(self, job):
        self.done.add(job.key)

    def skipped_job(self, job, reason):
        self.skipped[job.key] = {"spec": job.spec, "reason": str(reason)}
        self.failed.pop(job.key, None)

    def job_version(self, job, versions=None):
        if self.ver_fn is not None:
            try:
                return str(self.ver_fn(job) or "")
            except Exception:                                       # noqa: BLE001
                pass
        return str((versions or {}).get(job.mod) or (versions or {}).get("") or "")

    def failed_job(self, job, err="", versions=None):
        """-> True when this failure gave the pack up (GIVEUP_AFTER failures at the same converter version)"""
        self.failed[job.key] = self.clock()
        return self.giveup.record(job.key, self.job_version(job, versions), err)

    def retry_game(self, game):
        """explicit retry (GUI): the given-up packs of `game` and their cool-down are forgotten"""
        keys = self.giveup.retry(game)
        for k in keys:
            self.failed.pop(k, None)
        return keys

    def _todo(self, jobs, files, paused, versions, exclude):
        """jobs that could start now, in plan order, after cache / cool-down / pause / disk filtering (sets last_reason)."""
        self.last_reason = ""
        skip = set(exclude or ())
        todo = [j for j in jobs if not j.external and j.key not in self.done and j.key not in self.skipped and j.key not in skip
                and not job_cached(j, files, versions)]
        if not todo:
            return []
        if self.free_bytes() < MIN_FREE_BYTES:
            self.last_reason = "disk"
            return []
        todo = [j for j in todo if not self.giveup.blocked(j.key, self.job_version(j, versions))]
        if not todo:
            self.last_reason = "failed"
            return []
        now = self.clock()
        todo = [j for j in todo if self.failed.get(j.key, -1e18) + RETRY_S <= now or j.key not in self.failed]
        if not todo:
            self.last_reason = "cooldown"
            return []
        free = [j for j in todo if j.game not in paused]
        if not free:
            self.last_reason = "paused"
            return []
        return free

    def _pick(self, free, order):
        """fair pick: the game with the fewest started jobs wins; ties go to the player's order (rank), then plan order."""
        by_game = {}
        for j in free:
            by_game.setdefault(j.game, []).append(j)
        for arr in by_game.values():
            arr.sort(key=lambda j: order.get(j.key, 1 << 30))
        g = min(by_game, key=lambda g: (self.started.get(g, 0), self.rank(g), order.get(by_game[g][0].key, 1 << 30)))
        self.started[g] = self.started.get(g, 0) + 1
        return by_game[g][0]

    def next(self, jobs, files, paused=(), versions=None, live_busy=False, exclude=()):
        """-> Job or None. self.last_reason: "" (nothing left) | live | disk | paused | cooldown | idle
        exclude: job keys already being built by another background worker (the pool never starts one twice)."""
        if live_busy:
            self.last_reason = "live"                               # a world request jumps the queue: no background job starts now
            return None
        free = self._todo(jobs, files, paused, versions, exclude)
        if not free:
            return None
        order = {j.key: i for i, j in enumerate(jobs)}
        return sorted(free, key=lambda j: (self.rank(j.game), order.get(j.key, 1 << 30)))[0]

    def next_many(self, jobs, files, paused=(), versions=None, live_busy=False, limit=BG_WORKERS, exclude=()):
        """-> up to `limit` distinct jobs for the shared pool. The player's game order is the priority, but slots are
        dealt FAIRLY: one pack per game first, then a second pack per game, and so on. A lower game therefore gets its
        first pack as soon as a slot is free instead of waiting behind the whole Half-Life queue (no game starves),
        while a higher game still wins every tie. live_busy / disk / pause / cool-down stop every slot."""
        if live_busy:
            self.last_reason = "live"
            return []
        try:
            limit = max(0, int(limit))
        except (TypeError, ValueError):
            limit = 1
        free = self._todo(jobs, files, paused, versions, exclude)
        if not free or limit <= 0:
            return []
        order = {j.key: i for i, j in enumerate(jobs)}
        out = []
        while len(out) < limit and free:
            j = self._pick(free, order)
            out.append(j)
            free.remove(j)
        return out



def _version_ok(ver, current):
    """a pack of converter version `ver` is current when no current version is known, or it is the current one (+ optional zfix suffix)"""
    if not current:
        return True
    ver = str(ver or "")
    return ver == str(current) or ver.startswith(str(current) + "-")


def _row_parts(game, row):
    """progress-row parts this game shows -> {part: (ready, total)} (a shared row keeps only this game's mods, e.g. hl vs cs)"""
    parts = (row or {}).get("parts") if isinstance(row, dict) else None
    if not isinstance(parts, dict):
        return {}
    out = {}
    for k, v in parts.items():
        try:
            ready, total = int(v[0]), int(v[1])
        except (TypeError, ValueError, IndexError):
            continue
        if game.parts is not None and k not in game.parts:
            continue
        total = max(0, total)
        if total:
            out[str(k)] = (max(0, min(ready, total)), total)
    return out


def _job_category(game, job):
    """the progress category (and item identity) one build job belongs to; used when no progress row is passed in"""
    name = str(getattr(job, "name", "") or "")
    kind = str(getattr(job, "kind", "") or "")
    if game.id == "nfsu2":
        import nfsu2
        head, _sep, ident = name.partition(" ")
        ident = ident or name
        if head in ("car", "tune"):
            return ("cars" if ident in nfsu2.GARAGE_CARS else "cars_more"), ident
        return {"track": "tracks", "tile": "tiles", "city": "tiles", "room": "rooms"}.get(head, head or kind), ident
    if kind == "map":
        return ((str(getattr(job, "mod", "") or "") if game.parts is not None else "maps"),
                "%s/%s" % (getattr(job, "mod", ""), name))
    if kind == "models":
        return "models", str(getattr(job, "mod", "") or name)
    if game.id == "ut2004" or (kind == "spec" and not game.unity):
        return "maps", name
    if game.id.startswith("unity."):
        return "scenes", name
    if game.id in ("ro", "rose"):
        return ("maps" if game.id == "ro" else "zones"), name
    return kind or "maps", name


def _required_artifacts(category):
    """NFS garage / other cars need BOTH the car and the tune pack of one car before the car counts as done"""
    return frozenset(("car", "tune")) if category in ("cars", "cars_more") else None


def _classify(game, name, versions):
    """one cache file -> (category, item, artifact kind, version) for this game, or None (another game / junk / stale version).

    Every rule accepts only complete current-version packs: .tmp / .prezfix / .old / .part leftovers were rejected by the caller and an
    explicit converter version (when the companion knows it) rejects packs of older builds."""
    low = name.lower()
    versions = versions or {}
    hl_ver = versions.get("") or versions.get("hl") or ""
    if game.id in ("hl", "cs"):
        for mod in game.mods:
            for prefix, artifact in (("models-" + mod + "-", "models"), ("holo-" + mod + "-", "holo")):
                if low.startswith(prefix):
                    m = _VERSION_TAIL.search(name)
                    ver = m.group("ver") if m else ""
                    if not _version_ok(ver, hl_ver):
                        return None
                    return "models", name, artifact, ver
            if low.startswith(mod + "-"):
                m = re.match(r"^" + re.escape(mod) + r"-(?P<item>.+)-[0-9a-f]{16}-(?P<ver>" + _VERSION + r")\.bin$", name, re.I)
                if m:
                    if not _version_ok(m.group("ver"), hl_ver):
                        return None
                    return (mod if game.parts is not None else "maps"), m.group("item"), "map", m.group("ver")
    if game.id == "nfsu2":
        import nfsu2
        m = nfsu2.CACHE_FILE.match(name) or nfsu2.CACHE_FILE_LOOSE.match(name)
        if m:
            kind, ident = m.group(1), m.group(2)
            ver = m.group(3) if m.lastindex and m.lastindex >= 3 else ""
            if not _version_ok(ver, versions.get("nfsu2")):
                return None
            if kind in ("car", "tune"):
                return ("cars" if ident in nfsu2.GARAGE_CARS else "cars_more"), ident, kind, ver
            category = {"track": "tracks", "tile": "tiles", "city": "tiles", "room": "rooms"}.get(kind, kind)
            return category, ident, kind, ver
    if game.unity:
        m = _UNITY_PACK.match(name)
        if m and m.group("game").lower() == game.unity.lower():
            return "scenes", m.group("item"), "scene", ""           # the converter rev is inside the hash, not a name suffix
    if game.id == "ut2004":
        m = _UT2004_PACK.match(name)
        if m:
            if not _version_ok(m.group("ver"), versions.get("ut2004")):
                return None
            return "maps", m.group("item"), "map", m.group("ver")
    if game.id == "war3":
        m = _WAR3_PACK.match(name)
        if m:
            if not _version_ok(m.group("ver"), versions.get("war3")):
                return None
            return "maps", m.group("item"), "map", m.group("ver")
    if game.id == "ro" and low.startswith("ro/ro__") and low.endswith(".pack"):
        return "maps", name[len("ro/ro__"):-len(".pack")], "map", ""
    if game.id == "rose" and low.startswith("rose/rose__") and low.endswith(".rpg1"):
        return "zones", name[len("rose/rose__"):-len(".rpg1")], "zone", ""
    current = versions.get(game.id) or (versions.get(game.mods[0]) if game.mods else "")
    for prefix in game.cache_prefixes:
        if low.startswith(prefix.lower()):
            m = _GENERIC_PACK.match(name[len(prefix):])
            if m:
                if not _version_ok(m.group("ver"), current):
                    return None
                return ("maps" if game.parts is None else (game.parts[0] if game.parts else "maps")), m.group("item"), "map", m.group("ver")
    return None


def _category_stats(st):
    """-> (done items, items) of one collected category (cars need both artifacts)"""
    required = _required_artifacts(st.get("category", ""))
    done = 0
    items = {}
    for item, artifacts in st["items"].items():
        items[item] = sorted(artifacts)
        if required is None or required <= artifacts:
            done += 1
    return done, items


def estimate_breakdown(game_id, jobs, files, sizes, versions=None, row=None, log=None):
    """-> detailed per-category estimate. expected_bytes() uses this; the universal checker also asserts that every category's done
    count and bytes come from the same set of current-version files.

    {"cached": bytes of current-version packs, "expected": total, "done": n, "total": n,
     "categories": {part: {"done", "total", "remaining", "bytes", "avg", "files", "items"}}}"""
    game = gamereg.get(game_id)
    if game is None:
        game = gamereg.Game(game_id, game_id, mods=(game_id,), cache_prefixes=(game_id + "-",))
    sizes = sizes or {}
    versions = versions or {}
    parts = _row_parts(game, row)
    if not parts:                                                   # no progress row: the plan is the catalogue
        seen, counts = set(), {}
        for job in jobs or ():
            if getattr(job, "game", None) != game_id:
                continue
            cat, item = _job_category(game, job)
            if (cat, item) in seen:
                continue
            seen.add((cat, item))
            counts[cat] = counts.get(cat, 0) + 1
        parts = {k: (0, v) for k, v in counts.items()}

    categories, cached = {}, 0
    for rel in files or ():
        name = str(rel)
        if name.lower().endswith(_JUNK_SUFFIXES):
            continue
        classified = _classify(game, name, versions)
        if classified is None:
            continue
        cat, item, artifact, _ver = classified
        size = int(sizes.get(name, sizes.get(rel, 0)) or 0)
        cached += size
        st = categories.setdefault(cat, {"items": {}, "bytes": 0, "files": []})
        st["bytes"] += size
        st["files"].append(name)
        st["items"].setdefault(item, set()).add(artifact)

    out, expected, done_total, total_count = {}, float(cached), 0, 0
    for cat, (ready, total) in sorted(parts.items()):
        st = categories.get(cat) or {"items": {}, "bytes": 0, "files": []}
        st = dict(st, category=cat)
        done, items = _category_stats(st)
        done = min(done, total)
        total_count += total
        done_total += done
        avg = (st["bytes"] / done) if (done and st["bytes"]) else DEFAULT_BYTES.get(cat, DEFAULT_FALLBACK_BYTES)
        remaining = max(0, total - done)
        expected += remaining * avg
        out[cat] = {"done": done, "total": total, "remaining": remaining, "bytes": int(st["bytes"]), "avg": float(avg),
                    "files": sorted(st["files"]), "items": items, "ready": max(ready, done)}
    for cat, st in categories.items():                               # cached packs of a kind the row does not count as backlog (models, events)
        if cat in out:
            continue
        st = dict(st, category=cat)
        done, items = _category_stats(st)
        out[cat] = {"done": done, "total": done, "remaining": 0, "bytes": int(st["bytes"]),
                    "avg": float(st["bytes"] / done) if done else 0.0, "files": sorted(st["files"]), "items": items, "ready": done}

    if cached > 0 and total_count:
        fraction = done_total / float(total_count)
        bound = 6.0 * (cached / max(fraction, 0.05))
        if expected > bound:                                         # one odd category must not produce an absurd total
            raw, expected = expected, max(cached, bound)
            if log is not None and game_id not in _BOUND_LOGGED:
                _BOUND_LOGGED.add(game_id)
                log("preconvert: expected size of %s capped at %.1f GB (uncapped %.1f GB, %d/%d done)"
                    % (game_id, expected / 1e9, raw / 1e9, done_total, total_count))
    expected = max(int(round(expected)), int(cached))
    return {"cached": int(cached), "expected": expected, "done": done_total, "total": total_count, "categories": out}


def expected_bytes(game_id, jobs, files, sizes, versions=None, row=None, log=None):
    """-> (current cached bytes, expected total bytes) of one game: the current-version packs on disk + every remaining item of every
    progress category at that category's own average size (DEFAULT_BYTES before the first finished pack of a category)."""
    d = estimate_breakdown(game_id, jobs, files, sizes, versions=versions, row=row, log=log)
    return d["cached"], d["expected"]


def hold_reason(free_bytes):
    """"disk" when the cache drive is nearly full (all pre-conversion pauses with a message), else ''"""
    return "disk" if free_bytes < MIN_FREE_BYTES else ""
