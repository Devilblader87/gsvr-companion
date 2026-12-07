"""PRE-CONVERT: as soon as the companion finds a game (and at every start for games already found) every pack a world can request is built in
the background, so nobody waits for a conversion inside VRChat. Planning + scheduling here (no threads); Unity catalogues use directory listings and cached BuildSettings. The
companion's worker (State.preconvert_worker) runs the jobs through the builders that already serve world requests, so cache file names /
keys / formats stay exactly as they are and existing caches are reused (a job whose pack is in the cache is skipped).

  plan(index, ...)          -> [Job]  every map / scene / room / car / model pack of the installed games (the registry decides the games)
  Scheduler.next(...)       -> the next Job to build, or None (+ why): one at a time, game order = the player's order (Spiele tab),
                              a paused game is skipped, < MIN_FREE_BYTES free disk pauses everything, a live world request goes first
  expected_bytes(...)       real cached bytes + remaining jobs * the average size of that game's cached packs (a default before the first pack)

Jobs of RO / ROSE and the NFSU2 garage cars / tracks / city tiles are "external": their own managers (rosebuild, nfsprebuild) already do the
same job on detection; they are listed so the Games tab shows one queue, and the scheduler never starts them twice.
"""
import time

import gameprogress as gp
import gamereg
import steam

MIN_FREE_BYTES = 10 << 30          # below this free space on the cache drive nothing new is converted (clear message instead)
RETRY_S = 1800.0                   # a failed job is tried again after this long
DEFAULT_BYTES = {"map": 25 << 20, "spec": 10 << 20, "models": 30 << 20, "scene": 100 << 20}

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
    map_mods = plugins.apply("registry.preconvert", ["war3"])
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
            for c in e.get("cars") or []:
                ext = c in garage                                  # garage cars: nfsprebuild.py already builds them (car + tune) on detection
                jobs.append(Job("nfsu2", "spec", mod, "car " + c, "nfsu2.car." + c, external=ext))
                jobs.append(Job("nfsu2", "spec", mod, "tune " + c, "nfsu2.tune." + c, external=ext))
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


class Scheduler:
    """one background build at a time. State is only the failure cool-down and the player's game order; what is left is always
    plan() minus the cache, so a restart resumes exactly where it was."""

    def __init__(self, order=None, clock=time.monotonic, free_bytes=None):
        self.order = list(order or [])
        self.clock = clock
        self.free_bytes = free_bytes or (lambda: 1 << 60)
        self.failed = {}                                            # job key -> time of the failure
        self.done = set()                                           # models jobs (no cache name to look up) that ran fine this session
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

    def failed_job(self, job):
        self.failed[job.key] = self.clock()

    def next(self, jobs, files, paused=(), versions=None, live_busy=False):
        """-> Job or None. self.last_reason: "" (nothing left) | live | disk | paused | cooldown | idle"""
        self.last_reason = ""
        if live_busy:
            self.last_reason = "live"                               # a world request jumps the queue: no background job starts now
            return None
        todo = [j for j in jobs if not j.external and j.key not in self.done and not job_cached(j, files, versions)]
        if not todo:
            return None
        if self.free_bytes() < MIN_FREE_BYTES:
            self.last_reason = "disk"
            return None
        now = self.clock()
        todo = [j for j in todo if self.failed.get(j.key, -1e18) + RETRY_S <= now or j.key not in self.failed]
        if not todo:
            self.last_reason = "cooldown"
            return None
        free = [j for j in todo if j.game not in paused]
        if not free:
            self.last_reason = "paused"
            return None
        order = {j.key: i for i, j in enumerate(jobs)}
        return sorted(free, key=lambda j: (self.rank(j.game), order[j.key]))[0]


def expected_bytes(game_id, jobs, files, sizes, versions=None):
    """-> (cached_bytes, expected_total_bytes) of one game: real bytes on disk + the remaining jobs at the average size of its cached packs"""
    mine = [j for j in jobs if j.game == game_id and not j.external]
    done = [j for j in mine if job_cached(j, files, versions)]
    left = [j for j in mine if j not in done]
    cached = 0
    reg = gamereg.get(game_id)
    if reg is not None:
        cached = gp.cache_bytes(sizes, reg.cache_prefixes)
    n_done = len(done)
    avg = (cached / n_done) if n_done and cached else DEFAULT_BYTES.get(left[0].kind if left else "map", 20 << 20)
    return cached, int(cached + avg * len(left))


def hold_reason(free_bytes):
    """"disk" when the cache drive is nearly full (all pre-conversion pauses with a message), else ''"""
    return "disk" if free_bytes < MIN_FREE_BYTES else ""
