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


def pack_hit(files, prefix, extension, version=""):
    """Match a complete converter pack, including optional version/post-pass suffixes.

    Input hashes are exactly 16 hex digits. A catalogue ID prefix alone must
    not mistake another ID, a temporary output or a backup for a ready pack.
    """
    tail = re.escape(str(version)) + r"(?:-[a-z0-9-]+)?" if version else r"[vs]-[a-z0-9-]+"
    pattern = re.compile(r"^" + re.escape(prefix) + r"[0-9a-f]{16}-" + tail
                         + re.escape(extension) + r"$", re.I)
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


def entry(game_id, name, parts, failed_items=None, building=0, eta_s=-1, paused=False, source="", extra=None):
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
    out = {"id": str(game_id), "name": str(name or game_id), "total": total, "ready": ready,
           "building": max(0, int(building or 0)), "failed": len(uniq),
           "eta_s": eta if eta >= 0 else -1, "parts": clean,
           "paused": bool(paused), "priority": "paused" if paused else "auto"}
    if source:
        out["source"] = source
    if uniq:
        out["failed_items"] = uniq
    if extra:
        out.update(extra)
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


def hl_progress(index, files, versions=None, history=None, failures=None, paused=False, building=0):
    """Half-Life / GoldSrc family: one part per mod, ready = a cache pack <mod>-<map>-<sha>-<converter version>.bin."""
    versions = versions or {}
    maps = _hl_maplists(index)
    if not maps:
        return None
    parts, failed = {}, []
    for mod, names in sorted(maps.items()):
        ver = versions.get(mod) or versions.get("") or ""
        parts[mod] = part(names, lambda name: pack_hit(files, mod + "-" + name + "-", ".bin", ver))
        for f in (failures or {}).get("hl", ()):
            if str(f.get("name", "")).startswith(mod + "/"):
                failed.append(f)
    # Model packs (models-<mod>-<hash>-<version>.gsm) are not map packs.
    # Missing maps are not queued work: they are converted when a world requests them.
    return entry("hl", "Half-Life / GoldSrc", parts, failed, building=building, eta_s=-1,
                 paused=paused, source="hl", extra={"on_demand": True})


def _nfsu2_tile_files(files):
    names, total = set(), 0
    for f in files or ():
        m = nfsu2.PACK_FILE.match(str(f))
        if m and m.group(1) == "tile":
            total += 1
            names.add(m.group(2))
    return len(names), total


def nfsu2_progress(index, files, cache_dir=None, versions=None, entry_data=None, tile_state=None, history=None,
                   failures=None, paused=False, building=0):
    """NFSU2: cars / tracks / rooms from the index + nfsu2.track_ids(), city tiles from the tile pre-build plan / cache."""
    e = (index or {}).get(nfsu2.MOD) or {}
    if not e and not entry_data:
        return None
    e = e or entry_data
    ver = (versions or {}).get(nfsu2.MOD)
    tracks = nfsu2.track_ids(e, cache_dir=cache_dir, version=ver)
    cars = e.get("cars") or []
    rooms = e.get("rooms") or []
    tile_state = tile_state or {}

    parts = {
        "cars": part(cars, lambda c: pack_hit(files, "nfsu2-car-%s-" % c, ".gsn")),
        "tracks": part(tracks, lambda t: pack_hit(files, "nfsu2-track-%s-" % t, ".gsn")),
        "rooms": part(rooms, lambda r: pack_hit(files, "nfsu2-room-%s-" % r, ".gsn")),
    }
    tile_ready, _tile_cached = _nfsu2_tile_files(files)
    tile_total = max(int(tile_state.get("total") or 0), tile_ready)
    parts["tiles"] = [min(tile_ready, tile_total), tile_total]

    failed = list((failures or {}).get("nfsu2", ()))
    if tile_state.get("failed"):
        failed.append(failure_item("city tiles", "%d tile build(s) failed" % int(tile_state["failed"])))

    remaining = {k: max(0, v[1] - v[0]) for k, v in parts.items()}
    eta_sum, eta_known = 0.0, True
    for kind, prefix in (("cars", "car "), ("tracks", "track "), ("tiles", "tile "), ("rooms", "room ")):
        left = remaining.get(kind, 0)
        if not left:
            continue
        avg = history_average(history, "models", nfsu2.MOD, prefix)
        if avg:
            eta_sum += left * avg
        else:
            eta_known = False
    eta = 0 if sum(remaining.values()) == 0 else (int(round(eta_sum)) if eta_known and eta_sum else -1)
    return entry("nfsu2", nfsu2.NAME, parts, failed, building=building, eta_s=eta, paused=paused, source="nfsu2")


def _pack_progress(conv, state, kind_filter, files, prefix, suffix, failures=None, paused=False, building=0, history=None):
    packs = (state or {}).get("packs") or {}
    specs = getattr(conv, "PACKS", None) or {}
    names = [n for n, spec in specs.items() if isinstance(spec, dict) and kind_filter(spec)]
    ready_by_state = {n for n, p in packs.items() if isinstance(p, dict) and p.get("state") == "fresh"}
    errors = {n: p.get("error") for n, p in packs.items() if isinstance(p, dict) and p.get("error")}
    p = part(names, lambda n: n in ready_by_state or cache_hit(files, prefix + n, suffix))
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


def rose_progress(conv, state, files, failures=None, paused=False, building=0, history=None):
    """ROSE: one part "zones" (PACKS entries of kind zone; the lobby / avatar packs are not zones)."""
    if (conv is None and not state) or not _has_install_or_packs(state):
        return None
    p, failed, eta = _pack_progress(conv, state, lambda spec: spec.get("kind") == "zone", files,
                                    "rose__", ".rpg1", failures, paused, building, history)
    if p[1] == 0:
        return None
    return entry("rose", "ROSE Online", {"zones": p}, failed, building=building, eta_s=eta, paused=paused, source="rose")


def ro_progress(conv, state, files, failures=None, paused=False, building=0, history=None):
    """Ragnarok Online: one part "maps" = ro_conv.MAP_ORDER (the world loads every map pack at once)."""
    if (conv is None and not state) or not _has_install_or_packs(state):
        return None
    order = list(getattr(conv, "MAP_ORDER", ()) or ())
    # The build manager's PACKS also carries audio / ui / npc packs (rosebuild merge); MAP_ORDER is the map catalogue.
    packs = (state or {}).get("packs") or {}
    ready_by_state = {n for n, p in packs.items() if isinstance(p, dict) and p.get("state") == "fresh"}
    errors = {n: p.get("error") for n, p in packs.items() if isinstance(p, dict) and p.get("error")}
    p = part(order, lambda n: n in ready_by_state or cache_hit(files, "ro__" + n, ".pack"))
    failed = [failure_item(n, errors[n]) for n in order if n in errors]
    for f in (failures or ()):
        failed.append(f)
    secs = [packs[n].get("seconds") for n in order if isinstance(packs.get(n), dict) and packs[n].get("seconds")]
    left = p[1] - p[0]
    eta = estimate_eta(left, average(secs))
    if p[1] == 0:
        return None
    return entry("ro", "Ragnarok Online", {"maps": p}, failed, building=building, eta_s=eta, paused=paused, source="ro")


def unity_progress(games, scenes_by_game, files, failures=None, paused=(), building=0, history=None, names=None):
    """Unity games: one status.json row "unity.<game>" with one part per scene (unitygame.scene_names)."""
    out = {}
    names = names or {}
    paused = set(paused or ()) if not isinstance(paused, bool) else ({"unity"} if paused else set())
    for gid in sorted(games or ()):
        scenes = scenes_by_game.get(gid) or []
        p = part(scenes, lambda s, _g=gid: (cache_hit(files, "unity-%s-%s-" % (_g, s), ".gup") or cache_hit(files, "unity2-%s-%s-" % (_g, s), ".gup")))
        failed = [f for f in (failures or {}).get("unity." + gid, ())]
        left = p[1] - p[0]
        avg = history_average(history, "models", None, "unity." + gid) if history else 0
        eta = estimate_eta(left, avg)
        out["unity." + gid] = entry("unity." + gid, names.get(gid) or gid, {"scenes": p}, failed,
                                    building=building, eta_s=eta, paused=("unity." + gid in paused or "unity" in paused),
                                    source="unity")
    return out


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
                      source=row.get("source") or "plugin")
        for k in ("total", "ready", "failed", "paused", "priority"):
            if isinstance(row.get(k), (int, bool)):
                built[k] = row[k]
        out[gid] = built
    return out


def build(index=None, cache_dir=None, cache_files=None, hl_versions=None, history=None, build_rows=None,
          rose_state=None, rose_conv=None, ro_state=None, ro_conv=None, nfsu2_state=None, nfsu2_tracks=None,
          nfsu2_versions=None, tile_state=None, unity_games=None, unity_scenes=None, unity_names=None,
          failures=None, paused=(), plugin_entries=None):
    """Assemble the whole "game_progress" object. Everything not passed in is derived defensively (no game data needed)."""
    if cache_files is None:
        try:
            cache_files = sorted(os.listdir(cache_dir)) if cache_dir else []
        except OSError:
            cache_files = []
    cache_files = [str(f) for f in cache_files]
    paused = set(paused or ())
    rows = {}

    # currently converting jobs (buildprog) per game family
    def jobs(pred):
        return sum(1 for j in (build_rows or ()) if isinstance(j, dict) and pred(j))

    hl = hl_progress(index, cache_files, hl_versions, history, failures, paused="hl" in paused, building=jobs(
        lambda j: j.get("kind") == "map" and j.get("mod") in set(mod for _a, (_n, mod) in steam.KNOWN_APPS.items())))
    if hl is not None:
        rows["hl"] = hl

    if nfsu2_state is not None or nfsu2_tracks is not None or (index or {}).get(nfsu2.MOD):
        n_build = (1 if (nfsu2_state or {}).get("current") else 0) + (1 if (nfsu2_tracks or {}).get("current") else 0) \
            + (1 if (tile_state or {}).get("current") else 0) + jobs(lambda j: j.get("mod") == nfsu2.MOD)
        row = nfsu2_progress(index, cache_files, cache_dir, nfsu2_versions, None, tile_state, history, failures,
                             paused="nfsu2" in paused, building=n_build)
        if row is not None:
            rows["nfsu2"] = row

    if rose_state is not None or rose_conv is not None:
        n_build = len((rose_state or {}).get("running") or ()) or (1 if (rose_state or {}).get("current") else 0)
        row = rose_progress(rose_conv, rose_state, cache_files, (failures or {}).get("rose"), "rose" in paused, n_build, history)
        if row is not None:
            rows["rose"] = row

    if ro_state is not None or ro_conv is not None:
        n_build = len((ro_state or {}).get("running") or ()) or (1 if (ro_state or {}).get("current") else 0)
        row = ro_progress(ro_conv, ro_state, cache_files, (failures or {}).get("ro"), "ro" in paused, n_build, history)
        if row is not None:
            rows["ro"] = row

    if unity_games:
        rows.update(unity_progress(unity_games, unity_scenes or {}, cache_files, failures, paused,
                                   jobs(lambda j: str(j.get("mod", "")).startswith("unity.")), history, unity_names))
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
