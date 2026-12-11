"""Loading package (2026-12-10): three ADDITIVE request forms. Nothing here is reached by an old request, so old worlds keep their
byte-identical answers (Bestandsschutz); a world learns the forms from status.json ("hold", "bundle", "url") or simply tries the URL
(an older companion answers 404 and the world falls back).

1. Held GET            GET /pack/held.bin
   The same slot and the same bytes as /pack/models.bin, but the answer is held while the request is queued / building (<= HOLD_MAX_S,
   the client keeps a held localhost request open for >= 120 s, warcraft3 docs/load_times.md) and for GRACE_S when nothing is pending
   and the slot holds nothing new (= the world's request line has not been read yet). One string load per request, no status poll.
   Expiry = 503 "pack not ready": the world's link rule treats that as busy and asks the same port again.

2. Bundle ("start box") [GSVR-REQ] models=<mod>.bundle.<name> req=<id>       or by URL (3)
   The COMPANION expands the name into its parts (recipes below; a plug-in game may bring `bundle_specs`). Answer = an ordinary GSB1 box
   (nfsu2.box_head) whose part 0 is a small JSON manifest:
       {"format": "gsvr-bundle", "v": 1, "name": "<mod>.bundle.<name>", "parts": [{"spec", "size"} ...],   <- box part i + 1
        "rest": [specs that did not fit BUNDLE_MAX / BUNDLE_PARTS: ask for them the usual way], "errors": ["spec: why" ...]}
   A part that cannot be built is left out and listed in "errors" (the others are served).
     gtavc.bundle.start            city2 + citylod + the 3 x 3 tile3 ring around the spawn + the world cars + paths2 / pop / water +
                                   weapons / pickups / wanted / sidejobs / radioinfo + hud + radar
     gtavc.bundle.area-<tile>      the tile3 ring around <tile> (respawn elsewhere, late join)
     gtavc.bundle.edge-<a>-<b>     the tiles of ring(<b>) that ring(<a>) does not have (crossing a tile border = one download)
     nfsu2.bundle.start            art.title, art.ui, art.ui2, music.index
     nfsu2.bundle.car-<id>         car.<id> + tune.<id>

3. URL per pack        GET /u/<spec>[~flag...].bin
   <spec> = one pack spec of URL_MODS (answer: that pack, the same cached file /pack/models.bin would serve) or a bundle name (answer:
   the box, its head's req field = the spec text, cut to 32 bytes). No request line, no shared slot: the answer depends on the URL only,
   so requests may overlap and arrive in any order. The GET is held while the pack is built (at most URL_BUILDS builds at once, live
   priority). Flags: ~mphy1 ~mphy2 ~vphy1 (the NFS car negotiation tokens of the request line). Behind the same loopback / Host / world
   gate as every other pack route. 404 = unknown spec, 503 = not installed / still busy, 500 = the build failed.
"""
import contextlib
import hashlib
import json
import os
import re
import threading
import time

import cacheguard
import nfsu2

HOLD_MAX_S = 110.0
GRACE_S = 6.0
BUNDLE_PARTS = 64                     # parts of a bundle box incl. the manifest (a CSV box keeps BATCH_PARTS = 24: old loaders)
BUNDLE_MAX = 96 * 1024 * 1024         # a bundle box may be bigger than a CSV box (90 MiB): the real cap is 100 MiB (packs of 103 MB decimal load), and
                                      # Stefan's real start set (citylod 12.1 + ring ~71 + cars 8.2 + data 7 MB, 2026-12-11) needs ~94 MiB without HUD / radar
START_EXTRA_CARS = ("taxi",)          # the world asks for the six gtavc.WORLD_CARS + the taxi (side job) in its car box
URL_MODS = ("gtavc", nfsu2.MOD)
URL_PARALLEL = 3
URL_RE = re.compile(r"^/u/([a-z0-9][a-z0-9_.\-]{2,63})((?:~[a-z0-9]{1,8}){0,4})\.bin$")
BUNDLE_RE = re.compile(r"^([a-z0-9]{2,16})\.bundle\.([a-z0-9][a-z0-9_\-]{0,31})$")
FLAGS = {"mphy1": ("mphy", True), "mphy2": ("mphy", 2), "vphy1": ("vphy", True)}
MANIFEST_DIR = "loadpkg"
MANIFEST_KEEP = 64

_url_builds = threading.BoundedSemaphore(URL_PARALLEL)


class NotFound(RuntimeError):
    pass


class Unavailable(RuntimeError):
    pass


def status_keys():
    """status.json capability keys (declared in tests/compat/status_additions.json)"""
    return {"hold": int(HOLD_MAX_S), "bundle": 1, "url": 1}


def is_bundle(spec):
    return BUNDLE_RE.match((spec or "").lower()) is not None


# ---------------------------------------------------------------------------------------------------------------- 1. held GET
def wait_held(state, max_s=HOLD_MAX_S, grace=GRACE_S, now=time.monotonic):
    """-> copy of the models slot for GET /pack/held.bin (see the module text). Only this request's thread waits."""
    t0 = now()
    with state.changed:
        while True:
            m = state.models
            st = m.get("state")
            busy = state.models_job is not None or st in ("building", "queued")
            if not state.world_ok:
                return dict(m)
            if busy:
                end = t0 + max_s
            elif st == "ready" and m.get("req") != getattr(state, "models_served", None):
                return dict(m)                                    # a finished request nobody downloaded yet
            elif st == "error" and getattr(state, "held_error_seen", None) != (m.get("mod"), m.get("req")):
                state.held_error_seen = (m.get("mod"), m.get("req"))
                return dict(m)                                    # an error is reported once; a later GET belongs to the next request
            else:
                end = t0 + min(grace, max_s)                      # idle / already served: the request line is still on its way
            t = now()
            if t >= end:
                return dict(m)
            state.changed.wait(min(end - t, 1.0))


def send_slot(h, state, s):
    """the slot `s` as /pack/models.bin would send it (box or one cached pack)"""
    if s.get("_parts"):
        return h._send_box(s)
    if s.get("state") != "ready" or not s.get("path"):
        return h._send(503, "pack not ready (%s)\n" % s.get("state"))
    if h.command != "HEAD":
        state.models_served = s.get("req")
    return _send_file(h, s["path"], s.get("key") or "")


def _send_file(h, path, key, extra=()):
    try:
        fh = cacheguard.served(path)
    except cacheguard.CacheDenied as e:
        return h._send(403, str(e) + "\n")
    except OSError:
        return h._send(503, "pack vanished\n")
    with fh:
        size = cacheguard.stream_size(fh)
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(size))
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-GSVR-Key", key)
        for k, v in extra:
            h.send_header(k, v)
        h.end_headers()
        if h.command != "HEAD":
            while True:
                b = fh.read(1 << 18)
                if not b:
                    break
                h.wfile.write(b)


def _send_parts(h, head, parts, key, extra=()):
    fhs = []
    try:
        for p in parts:
            fhs.append(cacheguard.served(p))
    except (OSError, cacheguard.CacheDenied) as e:
        for f in fhs:
            f.close()
        return h._send(403 if isinstance(e, cacheguard.CacheDenied) else 503, str(e) + "\n")
    try:
        total = len(head) + sum(cacheguard.stream_size(f) for f in fhs)
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(total))
        h.send_header("Cache-Control", "no-store")
        h.send_header("X-GSVR-Key", key)
        for k, v in extra:
            h.send_header(k, v)
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(head)
            for f in fhs:
                while True:
                    b = f.read(1 << 18)
                    if not b:
                        break
                    h.wfile.write(b)
    finally:
        for f in fhs:
            f.close()


# ---------------------------------------------------------------------------------------------------------------- 2. bundles
def _builder(state, base):
    """-> (builder, game_root) of an installed game, else Unavailable"""
    with state.lock:
        entry = state.index.get(base)
        own = state.ownership.get(base) if hasattr(state, "ownership") else None
    if entry is None:
        raise Unavailable("mod '%s' not allowed (%s)" % (base, own["reason"] if own else "unknown mod"))
    conv = state.models_conv(base + ".x")
    if base == nfsu2.MOD and getattr(state, "nfsmodels", None) is None:
        conv = None
    if conv is None or conv is getattr(state, "mconv", None) or not hasattr(conv, "build"):
        raise Unavailable("no converter for '%s'" % base)
    return conv, entry["game_root"]


def _read_json(path):
    with cacheguard.open_cache(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))


def _gtavc_city(state, conv, root, log):
    r = conv.build(state.args.cache_dir, "gtavc.city.a", root, log=log)
    d = _read_json(r["path"])
    tiles = {t["id"]: t for t in d.get("tiles") or [] if isinstance(t, dict) and "id" in t}
    if not tiles:
        raise RuntimeError("city index has no tiles")
    return d, tiles


def gtavc_ring(tiles, tid):
    """tile id -> [tid] + its neighbours that exist (index order of the neighbour list); unknown tile -> NotFound"""
    t = tiles.get(tid)
    if t is None:
        raise NotFound("unknown tile " + tid)
    out = [tid]
    for n in t.get("neighbours") or []:
        if n in tiles and n not in out:
            out.append(n)
    return out


def gtavc_spawn_tile(city, tiles):
    sp = city.get("spawn") or {}
    if sp.get("tile") in tiles:
        return sp["tile"]
    x, z = float(sp.get("x", 0.0)), float(sp.get("z", 0.0))

    def dist(t):
        b = t["bounds"]
        dx = b[0] - x if x < b[0] else (x - b[2] if x > b[2] else 0.0)
        dz = b[1] - z if z < b[1] else (z - b[3] if z > b[3] else 0.0)
        return dx * dx + dz * dz
    return min(tiles.values(), key=dist)["id"]


def gtavc_start_set(city, tiles):
    """what the GTA world needs before the player can stand on the street, in priority order (the box is filled in this order; the pre-build converts
    these first): index, city LOD, the 3 x 3 ring (spawn tile first), the parked cars, traffic / water data, the small game-data packs, weapons, then
    HUD + radar (optional in the world; they are the first to fall into the manifest's "rest" when the ring is heavy)."""
    import gtavc
    ring = gtavc_ring(tiles, gtavc_spawn_tile(city, tiles))
    cars = list(dict.fromkeys(tuple(gtavc.WORLD_CARS) + START_EXTRA_CARS))
    return (["gtavc.city2.a", "gtavc.citylod.a"] + ["gtavc.tile3." + t for t in ring] + ["gtavc.car2." + c for c in cars]
            + ["gtavc.paths2.a", "gtavc.pop.a", "gtavc.water.a", "gtavc.wanted.a", "gtavc.pickups.a", "gtavc.sidejobs.a", "gtavc.radioinfo.a", "gtavc.weapons.a",
               "gtavc.hud.a", "gtavc.radar.a"])


def start_first(specs, city):
    """pre-build order: the start set first (a fresh install / a converter update converts what the first join needs before the other 200 tiles),
    then `specs` as they were (minus what moved to the front). A broken index leaves the order alone."""
    try:
        tiles = {t["id"]: t for t in city.get("tiles") or [] if isinstance(t, dict) and "id" in t}
        first = gtavc_start_set(city, tiles) if tiles else []
    except Exception:                                            # noqa: BLE001 - the pre-build must start whatever the index looks like
        first = []
    seen = set(first)
    return first + [s for s in specs if s not in seen]


def gtavc_bundle(state, conv, root, name, log):
    city, tiles = _gtavc_city(state, conv, root, log)
    if name == "start":
        return gtavc_start_set(city, tiles)
    m = re.fullmatch(r"area-([a-z][0-9]{1,4})", name)
    if m:
        return ["gtavc.tile3." + t for t in gtavc_ring(tiles, m.group(1))]
    m = re.fullmatch(r"edge-([a-z][0-9]{1,4})-([a-z][0-9]{1,4})", name)
    if m:
        have = set(gtavc_ring(tiles, m.group(1)))
        return ["gtavc.tile3." + t for t in gtavc_ring(tiles, m.group(2)) if t not in have]
    raise NotFound("unknown gtavc bundle " + name)


def nfsu2_bundle(state, conv, root, name, log):
    if name == "start":
        return ["nfsu2.art.title", "nfsu2.art.ui", "nfsu2.art.ui2", "nfsu2.music.index"]
    m = re.fullmatch(r"car-([a-z0-9_]{1,24})", name)
    if m:
        return ["nfsu2.car." + m.group(1), "nfsu2.tune." + m.group(1)]
    raise NotFound("unknown nfsu2 bundle " + name)


RECIPES = {"gtavc": gtavc_bundle, nfsu2.MOD: nfsu2_bundle}


def bundle_specs(state, spec, log):
    """'<mod>.bundle.<name>' -> (builder, game_root, [part specs in priority order])"""
    import plugins
    m = BUNDLE_RE.match((spec or "").lower())
    if not m:
        raise NotFound("not a bundle name")
    base, name = m.groups()
    recipe = RECIPES.get(base)
    if recipe is None:
        g = plugins.game(base)
        recipe = getattr(g, "bundle_specs", None) if g is not None else None
    if recipe is None:
        raise NotFound("no bundles for '%s'" % base)
    conv, root = _builder(state, base)
    specs = list(dict.fromkeys(recipe(state, conv, root, name, log)))
    if not specs:
        raise NotFound("empty bundle " + spec)
    return conv, root, specs


def _write_manifest(cache_dir, data):
    d = os.path.join(cache_dir, MANIFEST_DIR)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "manifest-%s.json" % hashlib.sha1(data).hexdigest()[:20])
    if not os.path.isfile(path):
        tmp = path + ".%d.tmp" % threading.get_ident()
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        try:                                                     # a handful of tiny files: keep the newest MANIFEST_KEEP
            old = sorted((os.path.join(d, n) for n in os.listdir(d) if n.startswith("manifest-") and n.endswith(".json")), key=os.path.getmtime)
            for p in old[:-MANIFEST_KEEP]:
                os.remove(p)
        except OSError:
            pass
    else:
        try:
            os.utime(path, None)
        except OSError:
            pass
    return path


def build_bundle(state, spec, req, log):
    """-> dict(head, parts=[paths, manifest first], sizes, specs, rest, errors, size, key, cached, seconds). Raises NotFound / Unavailable /
    RuntimeError (nothing could be built)."""
    t0 = time.monotonic()
    spec = spec.lower()
    conv, root, want = bundle_specs(state, spec, log)
    cache_dir = state.args.cache_dir
    errs = {}
    if hasattr(conv, "build_many"):                              # gtavc: one converter process per worker builds all missing parts
        try:
            with (conv.live_scope(want) if hasattr(conv, "live_scope") else contextlib.nullcontext()):
                errs = dict(conv.build_many(cache_dir, want, root, log=log) or {})
        except Exception as ex:                                  # noqa: BLE001 - the per-part build below reports what is really missing
            log("bundle %s: batch build failed (%s), building part by part" % (spec, ex))
    parts, sizes, got, rest, errors, cached = [], [], [], [], [], True
    for sp in want:
        if len(parts) >= BUNDLE_PARTS - 1:
            rest.append(sp)
            continue
        e = errs.get(sp)
        r = None
        if not e:
            try:
                r = conv.build(cache_dir, sp, root, log=log)
            except Exception as ex:                              # noqa: BLE001 - one broken part must not fail the bundle
                e = str(ex)[:160]
        if r is None:
            errors.append("%s: %s" % (sp, re.sub(r'["\\\[\]\x00-\x1f]', " ", str(e))))      # plain text: a world reads the list without a JSON parser
            continue
        if r.get("parts"):                                       # a pack with extra part files cannot ride in a box
            errors.append("%s: has extra parts" % sp)
            continue
        if parts and sum(sizes) + r["size"] > BUNDLE_MAX:
            rest.append(sp)
            continue
        parts.append(r["path"]); sizes.append(r["size"]); got.append(sp); cached = cached and bool(r.get("cached"))
    if not parts:
        raise RuntimeError("bundle %s: no part could be built (%s)" % (spec, "; ".join(errors)[:200]))
    man = json.dumps({"format": "gsvr-bundle", "v": 1, "name": spec, "parts": [{"spec": s, "size": z} for s, z in zip(got, sizes)],
                      "rest": rest, "errors": errors}, separators=(",", ":")).encode("utf-8")
    man += b" " * (-len(man) % 4)
    mpath = _write_manifest(cache_dir, man)
    all_parts, all_sizes = [mpath] + parts, [len(man)] + sizes
    head = nfsu2.box_head(req if req is not None else spec, all_sizes)
    key = spec.split(".", 1)[0] + "-bundle-" + hashlib.sha1("|".join(os.path.basename(x) for x in all_parts).encode()).hexdigest()[:16]
    log("bundle %s: %d parts %d bytes, %d left for later, %d error(s) (%s in %.1f s)"
        % (spec, len(parts), sum(sizes), len(rest), len(errors), "all cached" if cached else "built", time.monotonic() - t0))
    return dict(head=head, parts=all_parts, sizes=all_sizes, specs=got, rest=rest, errors=errors, size=sum(all_sizes) + len(head), key=key,
                cached=cached, seconds=round(time.monotonic() - t0, 3))


def run_bundle(state, mod, req, log, notify):
    """models=<mod>.bundle.<name> on the request line (called by models.run_job): the box goes into the models slot like a CSV box"""
    r = build_bundle(state, mod, req, log)
    with state.lock:
        state.models.update(state="ready", mod=mod[:64], size=r["size"], key=r["key"], path=None, seconds=r["seconds"],
                            _parts=r["parts"], _head=r["head"], box=len(r["parts"]), box_errors=list(r["errors"]))
        state.seq += 1
        notify(state)
    return r


# ---------------------------------------------------------------------------------------------------------------- 3. URL per pack
def parse_url(path):
    """'/u/<spec>[~flag..].bin' -> (spec, {flags}) or None"""
    m = URL_RE.match(path or "")
    if not m:
        return None
    flags = {}
    for f in [x for x in m.group(2).split("~") if x]:
        if f not in FLAGS:
            return None
        flags[FLAGS[f][0]] = FLAGS[f][1]
    return m.group(1), flags


def _valid_single(spec):
    base = spec.split(".", 1)[0]
    if base == "gtavc":
        import gtavc
        p = gtavc.parse_spec(spec)
        if p is None:
            raise NotFound("bad gtavc pack spec")
        return "gtavc.%s.%s" % p
    if base == nfsu2.MOD:
        try:
            nfsu2.parse_spec(spec)
        except RuntimeError as e:
            raise NotFound(str(e))
        return spec
    raise NotFound("no URL packs for '%s'" % base)


def build_url(state, spec, flags, log):
    """-> ("box", bundle dict) or ("pack", build result). Runs in the HTTP thread of the request: that IS the hold."""
    import buildsched
    base = spec.split(".", 1)[0]
    if base not in URL_MODS:
        raise NotFound("no URL packs for '%s'" % base)
    with _url_builds:
        nfsu2.REQUEST.clear(); nfsu2.REQUEST.update(flags or {})             # thread-local: this request only
        try:
            with buildsched.SCHED.scope(buildsched.LIVE, buildsched.game_id(spec), request=("models", spec, None)):
                if is_bundle(spec):
                    return "box", build_bundle(state, spec, None, log)
                spec = _valid_single(spec)
                conv, root = _builder(state, base)
                return "pack", conv.build(state.args.cache_dir, spec, root, log=log)
        finally:
            nfsu2.REQUEST.clear()


def serve_url(h, state, path, log):
    p = parse_url(path)
    if p is None:
        return h._send(404, "not found\n")
    spec, flags = p
    t0 = time.monotonic()
    try:
        kind, r = build_url(state, spec, flags, log)
    except NotFound as e:
        return h._send(404, "no such pack: %s\n" % e)
    except Unavailable as e:
        return h._send(503, "pack not ready (%s)\n" % e)
    except Exception as e:                                       # noqa: BLE001 - a failed build is an answer, not a dropped connection
        log("url %s: ERROR %s" % (spec, e))
        return h._send(500, json.dumps({"error": str(e)[:200], "spec": spec}), "application/json")
    log("url %s: %s %d bytes after %.1f s" % (spec, kind, r["size"], time.monotonic() - t0))
    extra = (("X-GSVR-Spec", spec),)
    if kind == "box":
        return _send_parts(h, r["head"], r["parts"], r["key"], extra)
    if r.get("parts"):
        return h._send(500, json.dumps({"error": "pack has extra parts: ask on the request line", "spec": spec}), "application/json")
    return _send_file(h, r["path"], r.get("key") or "", extra)


def route(h, state, path, log):
    """the Handler calls this for /pack/held.bin and /u/...; True = answered"""
    if path == "/pack/held.bin":
        if h.command == "HEAD":
            with state.lock:
                s = dict(state.models)
        else:
            s = wait_held(state)
        send_slot(h, state, s)
        return True
    if path.startswith("/u/"):
        serve_url(h, state, path, log)
        return True
    return False
