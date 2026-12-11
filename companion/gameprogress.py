"""Per-game conversion progress -> status.json "game_progress" (and the GUI's Games overview).

The top-level status.json "games" list is the GAME-FOLDERS table (games.py: where an install was found). This module adds a
separate "game_progress" object with ONE row per installed / owned game:

  "game_progress": {"rev": 1, "games": {
      "nfsu2": {"id", "name", "total", "ready", "building", "failed", "eta_s", "paused", "priority",
                "parts": {"tracks": [ready, total], "tiles": [ready, total], "cars": [ready, total]},
                "failed_items": [{"name", "reason"}]},
      "ro": ..., "rose": ..., "hl": ..., "unity.<game>": ...}}

  ready / total = the game's catalogue (tracks, tiles, cars, maps, zones, scenes) against the conversion cache;
  on_demand    = maps are built on request; ready counts cached maps, not a pre-build backlog; no completion ETA.
  building     = items of this game converting right now (status.json "build" + the ROSE / RO managers + the pre-builds);
  failed       = the remembered failures (nfsprebuild's failure dict, rosebuild's pack errors, or this session's errors);
  eta_s        = seconds left from recent build durations PER KIND (-1 = unknown, 0 = nothing left);
  paused       = the player paused this game in the GUI (State.game_paused); priority = "paused" | "auto".

Truthfulness rules (2026-12-06, companion-truthful-status):
  * ready / total come from the real cache folder (file names AND sizes, incl. the ro/ and rose/ sub folders) and the install's catalogue,
    never from in-memory counters; "bytes" is the real size of this game's packs on disk;
  * "state" = paused | building | ready | on_demand | waiting_world | waiting; eta_s is only >= 0 while state == "building"
    (a game that waits for the world / is paused / is done never shows a remaining time);
  * "parts" is what the background pre-build really plans (it sums to ready / total); "ondemand_parts" are packs built only when a world
    asks (NFSU2 rooms, the non-garage cars): shown as counts, never counted as backlog;
  * Unity games are on demand: the catalogue is the scenes the worlds asked for (cached or failed), not the display names of the
    build settings (those never match a pack's scene key level<N>).

Pure functions + small adapters, stdlib only. The catalogue functions stay in their owner modules (nfsu2.track_ids,
ro_conv.PACKS / MAP_ORDER, rose_conv.PACKS, steam's map index, unitygame.scene_names); tests pass fake catalogues / cache
file lists and never need game data (test_gameprogress.py).
"""
import json
import os
import re

import nfsu2
import steam

REV = 1
MAX_FAILED_ITEMS = 24

# Part labels the public GUI knows (i18n keys gp.part.<label>). A plug-in may add its own; the GUI falls back to the key.
PART_KEYS = ("tracks", "tiles", "cars", "rooms", "maps", "zones", "scenes", "packs")


def _uniq(seq):
    out, seen = [], set()
    for v in seq or ():
        if v is None:
            continue
        s = str(v)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def part(names, is_ready):
    """catalogue names + a ready predicate -> [ready, total] (duplicates and None entries ignored)."""
    names = _uniq(names)
    ready = 0
    for n in names:
        try:
            if is_ready(n):
                ready += 1
        except Exception:                                  # noqa: BLE001 - one odd catalogue row must not hide the game
            pass
    return [ready, len(names)]


def cache_hit(files, prefix, suffix=""):
    """True when an entry of `files` (cache file names) starts with prefix and ends with suffix (case-insensitive)."""
    p, s = (prefix or "").lower(), (suffix or "").lower()
    for f in files or ():
        low = str(f).lower()
        if low.startswith(p) and low.endswith(s):
            return True
    return False


def cache_count(files, prefix, suffix=""):
    p, s = (prefix or "").lower(), (suffix or "").lower()
    return sum(1 for f in files or () if str(f).lower().startswith(p) and str(f).lower().endswith(s))


_HASH16 = re.compile(r"-([0-9a-f]{16})(?=-)")
_IDX = [None, None, -1, None]            # (files object, its length) -> prefix index; one entry: every caller of one pass hands the same list


def _prefix_index(files):
    """{lower-case '<prefix>-' in front of a 16 hex input hash: [(full name, tail after '<hash>-')]} of a cache listing, built ONCE per listing.
    pack_hit / map_hit used to regex-scan the whole listing for every job (jobs x files: ~1 s of CPU per 2 s pass with 800 jobs x 8600 files,
    the companion burned a core and every other thread starved); now a job is one dict lookup + the same final check on its few candidates."""
    if _IDX[0] is files and _IDX[2] == len(files):
        return _IDX[3]
    idx = {}
    for f in files:
        name = str(f)
        low = name.lower()
        for m in _HASH16.finditer(low):
            idx.setdefault(low[:m.start() + 1], []).append((name, low[m.end() + 1:]))
    _IDX[0], _IDX[2], _IDX[3] = files, len(files), idx
    return idx


def pack_hit(files, prefix, extension, version=""):
    """Match a complete converter pack, including optional version/post-pass suffixes.

    Input hashes are exactly 16 hex digits. A catalogue ID prefix alone must
    not mistake another ID, a temporary output or a backup for a ready pack.
    """
    tail = re.escape(str(version)) + r"(?:-[a-z0-9-]+)?" if version else r"[vs]-[a-z0-9-]+"
    pattern = re.compile(r"^" + re.escape(prefix) + r"[0-9a-f]{16}-" + tail
                         + re.escape(extension) + r"$", re.I)
    if isinstance(files, list):
        return any(pattern.fullmatch(name) for name, _t in _prefix_index(files).get(str(prefix).lower(), ()))
    return any(pattern.fullmatch(str(f)) for f in files or ())


def estimate_eta(remaining, avg_seconds):
    """remaining items * the recent average duration of one item -> int seconds (-1 unknown; 0 when nothing is left)."""
    if remaining <= 0:
        return 0
    if not avg_seconds or avg_seconds <= 0:
        return -1
    return max(1, int(round(remaining * avg_seconds)))


def average(values):
    vals = [float(v) for v in values or () if isinstance(v, (int, float)) and v > 0]
    return (sum(vals) / len(vals)) if vals else 0.0


def history_average(history, kind, mod=None, name_prefix=None):
    """buildprog.TRACKER.history ("kind|mod|name" -> seconds) average for one kind / mod (optional name prefix)."""
    vals = []
    for key, secs in (history or {}).items():
        if not isinstance(key, str) or not isinstance(secs, (int, float)) or secs <= 0:
            continue
        bits = key.split("|", 2)
        if len(bits) != 3 or bits[0] != kind:
            continue
        if mod is not None and bits[1] != mod:
            continue
        if name_prefix is not None and not bits[2].startswith(name_prefix):
            continue
        vals.append(float(secs))
    return average(vals)


def failure_item(name, reason):
    return {"name": str(name or "?")[:80], "reason": str(reason or "?")[:200]}


def derive_state(total, ready, building, paused, hold, on_demand):
    """paused | building | ready | on_demand | disk_low | waiting_world | waiting  (one place, so every game uses the same words)"""
    if paused:
        return "paused"
    if building > 0:
        return "building"
    if total > 0 and ready >= total:
        return "ready"
    if on_demand:
        return "on_demand"
    if hold == "disk":
        return "disk_low"
    if hold in ("world", "play"):
        return "waiting_world"
    return "waiting" if total > ready else "ready"


def entry(game_id, name, parts, failed_items=None, building=0, eta_s=-1, paused=False, source="", extra=None, hold="",
          on_demand=False, ondemand_parts=None, bytes_on_disk=0):
    """One status.json game_progress row (see the module doc). Parts with no catalogue rows are kept out of the sum."""
    clean = {}
    for k, v in (parts or {}).items():
        try:
            r, t = int(v[0]), int(v[1])
        except (TypeError, ValueError, IndexError):
            continue
        clean[str(k)] = [max(0, min(r, t)), max(0, t)]
    total = sum(t for _r, t in clean.values())
    ready = sum(r for r, _t in clean.values())
    items = [failure_item(f.get("name"), f.get("reason")) if isinstance(f, dict) else failure_item(f, "?") for f in (failed_items or [])]
    seen, uniq = set(), []
    for f in items:
        key = (f["name"], f["reason"])
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    uniq = uniq[:MAX_FAILED_ITEMS]
    try:
        eta = int(eta_s)
    except (TypeError, ValueError):
        eta = -1
    building = max(0, int(building or 0))
    on_demand = bool(on_demand or (extra or {}).get("on_demand"))
    state = derive_state(total, ready, building, bool(paused), hold, on_demand)
    out = {"id": str(game_id), "name": str(name or game_id), "total": total, "ready": ready,
           "building": building, "failed": len(uniq),
           "eta_s": eta if (eta >= 0 and state == "building") else -1, "parts": clean,   # a remaining time only while work really runs
           "paused": bool(paused), "priority": "paused" if paused else "auto", "state": state, "bytes": int(bytes_on_disk or 0)}
    if hold:
        out["hold"] = hold
    if ondemand_parts:
        out["ondemand_parts"] = {str(k): [max(0, int(v[0])), max(0, int(v[1]))] for k, v in ondemand_parts.items()}
    if source:
        out["source"] = source
    if uniq:
        out["failed_items"] = uniq
    if extra:
        out.update(extra)
    return out


def cache_bytes(sizes, prefixes):
    """real size on disk of the cache files (name -> bytes) that start with one of the prefixes (case-insensitive)"""
    pre = tuple(str(p).lower() for p in prefixes if p)
    if not pre:
        return 0
    return sum(int(sz or 0) for name, sz in (sizes or {}).items() if str(name).lower().startswith(pre))


def scan_cache(cache_dir):
    """-> {relative name: size} of the cache folder plus its ro/ and rose/ sub folders (their packs live there: "ro/ro__prontera.pack").
    The one disk read behind every count and size of the progress model (cached 5 s by the caller)."""
    out = {}
    if not cache_dir:
        return out
    for sub in ("", "ro", "rose"):
        d = os.path.join(cache_dir, sub) if sub else cache_dir
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_file():
                            out[(sub + "/" if sub else "") + e.name] = e.stat().st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return out


# ---------------------------------------------------------------------------------------------- game adapters
def _hl_maplists(index):
    """{mod: [map names]} of the GoldSrc installs in the map index (steam.KNOWN_APPS; war3 / other routes are not HL)."""
    out = {}
    known = set(mod for _appid, (_name, mod) in steam.KNOWN_APPS.items())
    for mod, e in (index or {}).items():
        if mod not in known or not isinstance(e, dict):
            continue
        names = sorted((e.get("maps") or {}).keys())
        if names:
            out[mod] = names
    return out


def hl_progress(index, files, versions=None, history=None, failures=None, paused=False, building=0, sizes=None, hold=""):
    """Half-Life / GoldSrc family (also Counter-Strike): one part per mod, ready = a cache pack <mod>-<map>-<sha>-<converter version>.bin.
    Pre-converted (preconvert.py): every map of the install is a job; ETA from the recent map build times, only while one builds."""
    versions = versions or {}
    maps = _hl_maplists(index)
    if not maps:
        return None
    parts, failed, by_part = {}, [], {}
    for mod, names in sorted(maps.items()):
        ver = versions.get(mod) or versions.get("") or ""
        parts[mod] = part(names, lambda name: pack_hit(files, mod + "-" + name + "-", ".bin", ver))
        by_part[mod] = cache_bytes(sizes, (mod + "-", "models-" + mod + "-", "holo-" + mod + "-"))
        for f in (failures or {}).get("hl", ()):
            if str(f.get("name", "")).startswith(mod + "/"):
                failed.append(f)
    # Model packs (models-<mod>-<hash>-<version>.gsm) are not map packs.
    # Missing maps are not queued work: they are converted when a world requests them.
    left = sum(max(0, t - r) for r, t in parts.values())
    eta = estimate_eta(left, history_average(history, "map"))
    return entry("hl", "Half-Life / GoldSrc", parts, failed, building=building, eta_s=eta, paused=paused, source="hl",
                 extra={"bytes_by_part": by_part}, hold=hold, bytes_on_disk=sum(by_part.values()))


def _nfsu2_tile_files(files):
    names, total = set(), 0
    for f in files or ():
        m = nfsu2.PACK_FILE.match(str(f))
        if m and m.group(1) == "tile":
            total += 1
            names.add(m.group(2))
    return len(names), total


def nfsu2_failure_applicable(failure, entry, skipped=None):
    """A remembered nfsu2 car/tune failure is applicable only while the capability index schedules that job.
    Traffic / parts libraries have no tuning parts: old companions remembered exit-1 tune failures for them, which are
    'not applicable' (the scheduler builds car + tune only for cars the install classifies as tuneable)."""
    name = failure.get('name', '') if isinstance(failure, dict) else str(failure)
    spec = name.replace('nfsu2/', 'nfsu2.').replace(' ', '.')
    if spec in (skipped or ()):
        return False
    bits = spec.split('.')
    if len(bits) != 3 or bits[0] != 'nfsu2' or bits[1] not in ('car', 'tune'):
        return True
    classes = (entry or {}).get('car_classes') or {}
    if bits[2] not in classes:
        return True                                        # unknown / older format: keep a real error
    return (bits[1], bits[2]) in set(nfsu2.car_jobs(entry))


def nfsu2_stale_failures(failures, entry, skipped=None):
    """remembered nfsu2 failures that the capability index has established as not applicable -> forget them"""
    return [f for f in (failures or ()) if not nfsu2_failure_applicable(f, entry, skipped)]


def nfsu2_progress(index, files, cache_dir=None, versions=None, entry_data=None, tile_state=None, history=None,
                   failures=None, paused=False, building=0, sizes=None, hold="", skipped=None):
    """NFSU2. Everything is pre-converted: the 29 garage cars (car + tune pack), the event tracks, the city tiles (nfsprebuild.py) and the
    rooms + the cars outside the garage (preconvert.py)."""
    e = (index or {}).get(nfsu2.MOD) or {}
    if not e and not entry_data:
        return None
    e = e or entry_data
    ver = (versions or {}).get(nfsu2.MOD)
    tracks = nfsu2.track_ids(e, cache_dir=cache_dir, version=ver)
    skipped = dict(skipped or {})
    classes = e.get('car_classes') or {}
    for car, row in classes.items():
        if row.get('not_buildable'):
            skipped['nfsu2.car.' + car] = row['not_buildable']
    jobs = [(kind, car) for kind, car in nfsu2.car_jobs(e) if 'nfsu2.' + kind + '.' + car not in skipped]
    cars = list(dict.fromkeys(car for kind, car in jobs))

    def car_ready(car):
        return all(pack_hit(files, 'nfsu2-%s-%s-' % (kind, car), '.gsn') for kind, cid in jobs if cid == car)

    garage = [c for c in cars if c in nfsu2.GARAGE_CARS]
    other = [c for c in cars if c not in nfsu2.GARAGE_CARS]
    rooms = e.get("rooms") or []
    tile_state = tile_state or {}

    parts = {
        "cars": part(garage, car_ready),
        "tracks": part(tracks, lambda t: pack_hit(files, "nfsu2-track-%s-" % t, ".gsn")),
    }
    tile_ready, _tile_cached = _nfsu2_tile_files(files)
    tile_total = max(int(tile_state.get("total") or 0), tile_ready)
    parts["tiles"] = [min(tile_ready, tile_total), tile_total]
    for k, v in (("rooms", part(rooms, lambda r: pack_hit(files, "nfsu2-room-%s-" % r, ".gsn"))),
                 ("cars_more", part(other, car_ready))):
        if v[1]:
            parts[k] = v

    # Old versions persisted these errors; do not keep library/tune misses red
    # after the new capability index has established that they are inapplicable.
    failed = [f for f in (failures or {}).get("nfsu2", ()) if nfsu2_failure_applicable(f, e, skipped)]
    if tile_state.get("failed"):
        failed.append(failure_item("city tiles", "%d tile build(s) failed" % int(tile_state["failed"])))

    remaining = {k: max(0, v[1] - v[0]) for k, v in parts.items()}
    eta_sum, eta_known = 0.0, True
    for kind, prefixes in (("cars", ("car ", "tune ")), ("cars_more", ("car ", "tune ")), ("tracks", ("track ",)), ("tiles", ("tile ",)),
                           ("rooms", ("room ",))):
        left = remaining.get(kind, 0)
        if not left:
            continue
        avgs = [history_average(history, "models", nfsu2.MOD, p) for p in prefixes]
        avgs = [a for a in avgs if a]
        if avgs:
            eta_sum += left * sum(avgs)
        else:
            eta_known = False
    eta = 0 if sum(remaining.values()) == 0 else (int(round(eta_sum)) if eta_known and eta_sum else -1)
    return entry("nfsu2", nfsu2.NAME, parts, failed, building=building, eta_s=eta, paused=paused, source="nfsu2", hold=hold,
                 bytes_on_disk=cache_bytes(sizes, ("nfsu2-",)),
                 extra={"not_applicable": [{"name": k, "reason": v} for k, v in skipped.items()]})


def _pack_progress(conv, state, kind_filter, files, prefix, suffix, failures=None, paused=False, building=0, history=None):
    packs = (state or {}).get("packs") or {}
    specs = getattr(conv, "PACKS", None) or {}
    names = [n for n, spec in specs.items() if isinstance(spec, dict) and kind_filter(spec)]
    ready_by_state = {n for n, p in packs.items() if isinstance(p, dict) and p.get("state") == "fresh"}
    errors = {n: p.get("error") for n, p in packs.items() if isinstance(p, dict) and p.get("error")}
    p = part(names, lambda n: n in ready_by_state or (n not in packs and cache_hit(files, prefix + n, suffix)))     # a stale / missing verdict of the build manager wins over a file that exists
    failed = [failure_item(n, errors[n]) for n in names if n in errors]
    for f in (failures or ()):
        failed.append(f)
    secs = [packs[n].get("seconds") for n in names if isinstance(packs.get(n), dict) and packs[n].get("seconds")]
    if not secs:
        secs = [v for k, v in (history or {}).items() if isinstance(v, (int, float)) and v > 0 and k.startswith("map|")]
    left = p[1] - p[0]
    eta = estimate_eta(left, average(secs))
    return p, failed, eta


def _has_install_or_packs(state):
    """True when this game is installed / usable or has at least one pack file (a hand-dropped pack counts)."""
    if not isinstance(state, dict):
        return False
    if state.get("install_ok"):
        return True
    for p in (state.get("packs") or {}).values():
        if not isinstance(p, dict):
            continue
        if p.get("state") in ("fresh", "stale", "error") or (p.get("bytes") or 0) > 0:
            return True
    return False


def rose_progress(conv, state, files, failures=None, paused=False, building=0, history=None, sizes=None, hold=""):
    """ROSE: one part "zones" (PACKS entries of kind zone; the lobby / avatar packs are not zones). "fresh" = the build manager's check of the
    pack file + sidecar in <cache>/rose (version / size), so a pack of an older converter is not ready."""
    if (conv is None and not state) or not _has_install_or_packs(state):
        return None
    p, failed, eta = _pack_progress(conv, state, lambda spec: spec.get("kind") == "zone", files,
                                    "rose/rose__", ".rpg1", failures, paused, building, history)
    if p[1] == 0:
        return None
    return entry("rose", "ROSE Online", {"zones": p}, failed, building=building, eta_s=eta, paused=paused, source="rose", hold=hold,
                 bytes_on_disk=cache_bytes(sizes, ("rose/rose__",)))


def ro_progress(conv, state, files, failures=None, paused=False, building=0, history=None, sizes=None, hold=""):
    """Ragnarok Online: one part "maps" = ro_conv.MAP_ORDER (the world loads every map pack at once). Ready = "fresh" (current converter)."""
    if (conv is None and not state) or not _has_install_or_packs(state):
        return None
    order = list(getattr(conv, "MAP_ORDER", ()) or ())
    # The build manager's PACKS also carries audio / ui / npc packs (rosebuild merge); MAP_ORDER is the map catalogue.
    packs = (state or {}).get("packs") or {}
    ready_by_state = {n for n, p in packs.items() if isinstance(p, dict) and p.get("state") == "fresh"}
    errors = {n: p.get("error") for n, p in packs.items() if isinstance(p, dict) and p.get("error")}
    p = part(order, lambda n: n in ready_by_state or (n not in packs and cache_hit(files, "ro/ro__" + n, ".pack")))
    failed = [failure_item(n, errors[n]) for n in order if n in errors]
    for f in (failures or ()):
        failed.append(f)
    secs = [packs[n].get("seconds") for n in order if isinstance(packs.get(n), dict) and packs[n].get("seconds")]
    left = p[1] - p[0]
    eta = estimate_eta(left, average(secs))
    if p[1] == 0:
        return None
    return entry("ro", "Ragnarok Online", {"maps": p}, failed, building=building, eta_s=eta, paused=paused, source="ro", hold=hold,
                 bytes_on_disk=cache_bytes(sizes, ("ro/ro__",)))


def _scene_sort(name):
    m = re.match(r"^level(\d+)$", name)
    return (0, int(m.group(1)), "") if m else (1, 0, name)


UNITY_PACK = re.compile(r"^unity2?-(?P<game>[a-z0-9_]+)-(?P<scene>.+)-[0-9a-f]{16}\.gup$", re.I)


def unity_scenes_cached(files, game):
    """scene keys (level<N> / main-resolved level name) with a finished pack in the cache for this game (v1 and v2 packs count once)"""
    out = set()
    for f in files or ():
        m = UNITY_PACK.match(str(f))
        if m and m.group("game").lower() == game:
            out.add(m.group("scene").lower())
    return out


def unity_progress(games, scenes_by_game, files, failures=None, paused=(), building=0, history=None, names=None, sizes=None,
                   requested=None, holds=None, levels=None):
    """Unity games: one status.json row "unity.<game>". The catalogue is the pre-converted "main" scene plus every scene a world asked for: the packs in the cache
    plus scenes that failed or are building now. (The build settings' display names - scenes_by_game - never equal a pack's scene key
    level<N>, so they are only kept as info "install_scenes".)"""
    out = {}
    names = names or {}
    paused = set(paused or ()) if not isinstance(paused, bool) else ({"unity"} if paused else set())
    for gid in sorted(games or ()):
        rid = "unity." + gid
        cached = unity_scenes_cached(files, gid)
        asked = set(str(s).lower() for s in (requested or {}).get(gid, ()))
        fails = list((failures or {}).get(rid, ()))
        failed_scenes = {str(f.get("name", "")).split(".", 2)[-1].lower() for f in fails if str(f.get("name", "")).startswith(rid + ".")}
        lv = set(str(x).lower() for x in (levels or {}).get(gid, ()))                # EVERY loose scene of the install (level0..levelN)
        catalogue = sorted(lv | cached | asked | failed_scenes, key=_scene_sort) or ["main"]      # no scene list at all: the "main" job
        p = part(catalogue, lambda s: s in cached)
        is_paused = rid in paused or "unity" in paused
        bytes_ = cache_bytes(sizes, ("unity-%s-" % gid, "unity2-%s-" % gid))
        row = entry(rid, names.get(gid) or gid, {"scenes": p}, fails, building=(requested or {}).get("_building_" + gid, 0) or building,
                    eta_s=-1, paused=is_paused, source="unity", hold=(holds or {}).get(rid, ""),
                    extra={"install_scenes": len(scenes_by_game.get(gid) or [])}, bytes_on_disk=bytes_)
        out[rid] = row
    return out


def map_hit(mod, name, files, version=""):
    """True when `files` (cache file names) hold a finished pack of map `name` of game `mod` (one rule for the progress model AND the
    pre-convert scheduler: a job is done exactly when this is true)."""
    if mod in _HL_MODS():
        return pack_hit(files, mod + "-" + name + "-", ".bin", version)
    p = ("war3-%s@" % name) if mod == "war3" else ("%s-%s-" % (mod, name))
    ext = ".gup" if mod == "ut2004" else ".bin"
    if mod != "war3" and isinstance(files, list):
        return any(n.lower().endswith(ext) for n, _t in _prefix_index(files).get(p.lower(), ()))
    for f in files or ():
        low = str(f).lower()
        if low.startswith(p.lower()) and low.endswith(ext):
            if mod == "war3" or re.match(r"^[0-9a-f]{16}-", low[len(p):]):
                return True
    return False


def _HL_MODS():
    return set(mod for _a, (_n, mod) in steam.KNOWN_APPS.items())


def ondemand_game(gid, name, mod, index, files, failures=None, paused=False, building=0, sizes=None, ext=".bin", hold="",
                  prefix_of=None, cached_re=None, prefixes=(), history=None, version=""):
    """Catalogue-based maps: catalogue = the install's maps (index) plus every map already cached (all are pre-converted
    by preconvert.py); ready = a finished pack of that map in the cache. None when the game is not installed AND has no cache."""
    e = (index or {}).get(mod) or {}
    maps = sorted((e.get("maps") or {}).keys()) if isinstance(e.get("maps"), dict) else []
    cached = set()
    if cached_re is not None:
        for f in files or ():
            m = cached_re.match(str(f))
            if m:
                cached.add(m.group(1))
    names = sorted(set(maps) | cached)
    if not names:
        return None
    p = part(names, lambda n: map_hit(mod, n, files, version))
    failed = list((failures or {}).get(gid, ()))
    eta = estimate_eta(p[1] - p[0], history_average(history, "map", mod) or history_average(history, "models", mod))
    return entry(gid, name, {"maps": p}, failed, building=building, eta_s=eta, paused=paused, source=mod, hold=hold,
                 bytes_on_disk=cache_bytes(sizes, prefixes or (mod + "-",)))


def merge_plugin(entries, failures=None, paused=()):
    """plug-in game progress (plugins.py game_progress) -> normalized rows. `entries` is {game_id: row} or [row]."""
    out = {}
    rows = entries.values() if isinstance(entries, dict) else (entries or ())
    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        gid = str(row["id"])
        parts = row.get("parts") if isinstance(row.get("parts"), dict) else {}
        built = entry(gid, row.get("name") or gid, parts, row.get("failed_items") or (failures or {}).get(gid, ()),
                      building=row.get("building") or 0, eta_s=row.get("eta_s", -1), paused=gid in (paused or ()),
                      source=row.get("source") or "plugin", on_demand=bool(row.get("on_demand")),
                      extra={"on_demand": True} if row.get("on_demand") else None)
        for k in ("total", "ready", "failed", "paused", "priority", "bytes"):
            if isinstance(row.get(k), (int, bool)):
                built[k] = row[k]
        out[gid] = built
    return out


def build(index=None, cache_dir=None, cache_files=None, hl_versions=None, history=None, build_rows=None,
          rose_state=None, rose_conv=None, ro_state=None, ro_conv=None, nfsu2_state=None, nfsu2_tracks=None,
          nfsu2_versions=None, tile_state=None, unity_games=None, unity_scenes=None, unity_names=None,
          failures=None, paused=(), plugin_entries=None, cache_sizes=None, holds=None, requested=None, unity_levels=None, nfsu2_skipped=None):
    """Assemble the whole "game_progress" object. Everything not passed in is derived defensively (no game data needed).
    cache_sizes = {relative file name: bytes} (scan_cache); holds = {game id: "user" | "world" | "play"} (why background work waits)."""
    if cache_sizes is None:
        cache_sizes = scan_cache(cache_dir) if cache_files is None else {str(f): 0 for f in cache_files}
    if cache_files is None:
        cache_files = sorted(cache_sizes)
    cache_files = [str(f) for f in cache_files]
    top_files = [f for f in cache_files if "/" not in f]                 # packs of the cache folder itself (ro/ and rose/ are matched by prefix)
    paused = set(paused or ())
    holds = holds or {}
    rows = {}

    # currently converting jobs (buildprog) per game family
    def jobs(pred):
        return sum(1 for j in (build_rows or ()) if isinstance(j, dict) and j.get("state", "building") == "building" and pred(j))      # a job the scheduler holds (waiting / paused) is not converting

    hl_mods = set(mod for _a, (_n, mod) in steam.KNOWN_APPS.items())
    hl = hl_progress(index, top_files, hl_versions, history, failures, paused="hl" in paused,
                     building=jobs(lambda j: j.get("kind") == "map" and j.get("mod") in hl_mods), sizes=cache_sizes, hold=holds.get("hl", ""))
    if hl is not None:
        rows["hl"] = hl

    if nfsu2_state is not None or nfsu2_tracks is not None or (index or {}).get(nfsu2.MOD):
        # the managers' "current" and the converter rows of status.json "build" describe the SAME builds: count each build once (the larger number)
        n_build = max((1 if (nfsu2_state or {}).get("current") else 0) + (1 if (nfsu2_tracks or {}).get("current") else 0)
                      + max(1 if (tile_state or {}).get("current") else 0, int((tile_state or {}).get("running") or 0)),
                      jobs(lambda j: j.get("mod") == nfsu2.MOD))
        row = nfsu2_progress(index, top_files, cache_dir, nfsu2_versions, None, tile_state, history, failures,
                             paused="nfsu2" in paused, building=n_build, sizes=cache_sizes, hold=holds.get("nfsu2", ""),
                             skipped={**((nfsu2_state or {}).get("skipped") or {}), **(nfsu2_skipped or {})})
        if row is not None:
            rows["nfsu2"] = row

    if rose_state is not None or rose_conv is not None:
        n_build = len((rose_state or {}).get("running") or ()) or (1 if (rose_state or {}).get("current") else 0)
        row = rose_progress(rose_conv, rose_state, cache_files, (failures or {}).get("rose"), "rose" in paused, n_build, history,
                            cache_sizes, holds.get("rose", ""))
        if row is not None:
            rows["rose"] = row

    if ro_state is not None or ro_conv is not None:
        n_build = len((ro_state or {}).get("running") or ()) or (1 if (ro_state or {}).get("current") else 0)
        row = ro_progress(ro_conv, ro_state, cache_files, (failures or {}).get("ro"), "ro" in paused, n_build, history,
                          cache_sizes, holds.get("ro", ""))
        if row is not None:
            rows["ro"] = row

    if unity_games:
        req = dict(requested or {})
        for j in build_rows or ():
            bits = str((j or {}).get("mod", "")).split("@")[0].split(".")
            if len(bits) >= 3 and bits[0] == "unity" and bits[1] in unity_games:
                req.setdefault(bits[1], set()).add(bits[2])
                req["_building_" + bits[1]] = req.get("_building_" + bits[1], 0) + 1
        rows.update(unity_progress(unity_games, unity_scenes or {}, top_files, failures, paused, 0, history, unity_names,
                                   cache_sizes, req, holds, unity_levels))

    # games whose index / cache is all the progress there is (packs built when the world asks)
    def active(mod):
        return (jobs(lambda j: str(j.get("mod", "")).split(".")[0].split("@")[0] == mod)
                + sum(1 for j in (build_rows or ()) if isinstance(j, dict) and j.get("kind") == mod))

    import plugins
    map_games = [
        ("ut2004", "Unreal Tournament 2004", "ut2004", ".gup", None, None),
        ("war3", "Warcraft III", "war3", ".bin", None, lambda n: "war3-%s@" % n),
    ]
    for gid, name, mod, ext, cre, pre in plugins.apply("registry.progress", map_games):
        if gid in (plugin_entries or {}):
            continue                                                     # a plug-in that reports its own progress wins
        row = ondemand_game(gid, name, mod, index, top_files, failures, gid in paused, active(mod), cache_sizes, ext, holds.get(gid, ""),
                            pre, cre, history=history)
        if row is not None:
            rows[gid] = row
    rows.update(merge_plugin(plugin_entries, failures, paused))
    return {"rev": REV, "games": rows}


class FailureBook:
    """Remembered conversion failures of this companion (session + optional JSON file in the cache folder).

    Used for the games whose failures have no pre-build memory of their own (HL map requests, Unity scenes). The
    pre-build memories (nfsprebuild.failed, rosebuild's per pack errors) are read directly by the adapters instead."""

    def __init__(self, path=None, limit=200):
        self.path, self.limit = path, max(1, int(limit))
        self._d = {}
        self._load()

    def _load(self):
        if not self.path:
            return
        try:
            with open(self.path, encoding="utf-8") as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                self._d = {str(g): [failure_item(f.get("name"), f.get("reason")) for f in v if isinstance(f, dict)]
                           for g, v in d.items() if isinstance(v, list)}
        except (OSError, ValueError):
            self._d = {}

    def _save(self):
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._d, fh)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def remember(self, game, name, reason):
        g = str(game)
        item = failure_item(name, reason)
        cur = [f for f in self._d.get(g, ()) if f.get("name") != str(name)]
        if len(cur) == len(self._d.get(g, ())) and (self._d.get(g) or [None])[-1] == item:
            return                                          # unchanged: no disk write
        cur.append(item)
        self._d[g] = cur[-self.limit:]
        self._save()

    def forget(self, game, name=None):
        g = str(game)
        before = len(self._d.get(g, ()))
        if name is None:
            existed = g in self._d
            self._d.pop(g, None)
        else:
            self._d[g] = [f for f in self._d.get(g, ()) if f.get("name") != str(name)]
            existed = len(self._d[g]) != before
        if existed:
            self._save()

    def items(self, game):
        return list(self._d.get(str(game), ()))

    def as_dict(self):
        return {g: list(v) for g, v in self._d.items()}
