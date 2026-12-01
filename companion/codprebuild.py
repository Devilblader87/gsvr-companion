"""Call of Duty: World at War PRE-BUILD (companion 0.9.66-cod8): once the player's CoD install is found, every pack the CoD world asks
for is built in the background, so a first match / class change / map vote / zombie game is a cache hit instead of a 1-2 minute wait.
Stdlib only. Same rules as the RO / ROSE background prebuild (rosebuild.py) and the model prewarm (companion.models_worker):

  * ONE build at a time, at the lowest priority (the converters run with runtime.low_priority_kwargs, like every build);
  * PAUSE: no new item starts while the player is in the GSVR world of ANOTHER game (State.pause_background, the owner's laptop rule)
    or while a live request of a world is pending / building (map slots current / next, the models slot). comp-preempt: a live
    models= request ABORTS the item running now (preempt(): converter subprocess killed, half-written .tmp removed, the item stays in
    the plan and is built again after the live request) unless it is already past PREEMPT_KEEP_PCT (then it finishes: it is nearly
    done, the live build runs beside it in its own thread); a live request for exactly that item waits for it (wait_same) and is
    then a cache hit instead of a second converter on the same cache file;
  * ORDER (plan): the default weapon pack (with CUIM: host panel / class menu / loadscreen images), the 5 default class loadouts
    (classTable.csv: Assault, Spec Ops, Heavy Gunner, Demolitions, Sniper as the world's GsvrCodClass.LoadoutModOf requests them),
    the 4 nation packs (snd_<nation>), then the 23 MP maps in the TDM board order (mp_dome first), then Nazi Zombies (zm_asylum + the
    Verrueckt map, cod10: zm_sumpf + the Shi No Numa map with the hellhounds; cod11: the zombie WEAPONS pack zmw_<map> next to each
    zm_<map>, so a wall buy / box weapon is no pack build; Nacht der Untoten only on demand, the German retail install has no zone for it);
  * PINNED: the pre-built loadout / nation / zombie packs are never dropped by WeaponBuilder.prune_loadouts (WeaponBuilder.pinned);
    the map packs were never pruned by count. Packs of OLDER converter versions (an update re-synced the converter) are deleted once
    the new converters exist (prune_stale), so a companion update does not leave 3-4 GB of dead CoD packs behind;
  * OFF: GUI setting "codwaw_prebuild" (Settings tab) -> companion --no-codwaw-prebuild; the world's own requests still build on demand.

status.json "codwaw_prebuild" = public(): {enabled, ready, total, bytes, current, paused, failed, done}; the GUI's Status tab shows
"CoD: 12 of 39 ready (1.4 GB)". Disk when all are ready: about 3.5 GB (23 maps 60-100 MB, 6 weapon packs ~70-100 MB, 4 nation packs
~73 MB, zombie packs zm_asylum ~94 MB + zm_sumpf ~101 MB, Verrueckt ~103 MB + Shi No Numa map)."""
import os, re, threading, time

import buildprog, codwaw

# classTable.csv default classes (GsvrCodCac.DefaultText) -> the catalogue codes of GsvrCodClass.LoadoutModOf (primary, secondary,
# lethal, tactical; flare / tabun are gear-only codes the world leaves out); test_codprebuild re-derives them from the world source
DEFAULT_CLASSES = ("svt.colt.frag", "tom.colt.frag", "t99l.nam.frag", "sg.wal.stk", "sprs.colt.frag.smk")
NATIONS = ("russian", "german", "marines", "japanese")
ZOMBIE_PREBUILD = ("nazi_zombie_asylum", "nazi_zombie_sumpf")   # zombie maps the world plays (GsvrCodZombies ZOMBIE MAP: Verrueckt, Shi No Numa; cod10)
FAIL_RETRY_S = 1800.0                           # a failed item is tried again after this long
IDLE_S = 2.0                                    # paused / nothing to do: look again after this long
STALL_S = 900.0                                 # comp-status: the item running now shows no converter progress change for this long = "stuck"
PREEMPT_KEEP_PCT = 70.0                         # comp-preempt: a live request aborts the running item only below this progress (else it finishes: <30 % left)
ALL_READY_S = 60.0                              # everything ready: re-check the plan (index rescans, new converter) this often
MAP_TAIL = re.compile(r"-(v-[0-9a-f]{12}(?:-z[0-9a-f]{8})?)\.bin$")     # + the z-fighting pass tail of MapConverter.version (-z<8 hex>)
MAP_FILE = re.compile(r"^codwaw-(.+?)-[0-9a-f]{16}-(v-[0-9a-f]{12}(?:-z[0-9a-f]{8})?)\.bin$")
WEAPON_TAIL = re.compile(r"-(v-[0-9a-f]{12})\.gsm$")


def zombie_code(mapname):
    """nazi_zombie_asylum -> zm_asylum (the world's GsvrCodZombies.ZombieCode)"""
    return "zm_" + mapname[len("nazi_zombie_"):]


def zombie_weapons_code(mapname):
    """cod11: nazi_zombie_asylum -> zmw_asylum (the world's GsvrCodZombies.ZmwMod: every MP-twin weapon of the map in one pack, codwaw-zwd)"""
    return "zmw_" + mapname[len("nazi_zombie_"):]


MAX_CLASSES = 10                                # codwaw-clsp: custom classes of the player (5, 10 from prestige 1)


def class_specs(value):
    """codwaw-clsp: '[GSVR-REQ] codclasses=ppsh.tok.frag,mg42.colt.frag' value -> the valid loadout specs (codwaw.loadout_codes), in order,
    without duplicates / default classes / the starter pack, at most MAX_CLASSES. Junk is dropped silently (the world log is untrusted)."""
    out = []
    for spec in (value or "").lower().split(",")[:MAX_CLASSES * 2]:
        spec = spec.strip()
        if not spec or spec in DEFAULT_CLASSES or spec in out:
            continue
        try:
            if not codwaw.loadout_codes(spec) or codwaw.AUDIO_LOADOUT.match(spec):
                continue
        except RuntimeError:
            continue
        out.append(spec)
        if len(out) >= MAX_CLASSES:
            break
    return out


def plan(entry, classes=()):
    """index entry of codwaw -> [(kind, name)] in build order; kind "models" (name = the models= mod) or "map" (name = the map).
    classes = the player's custom class specs (codwaw-clsp, world line codclasses=): right after the default weapon pack, before the
    default classes - the classes the player made himself are the ones he picks."""
    maps = (entry or {}).get("maps") or {}
    items = [("models", codwaw.MOD)]
    items += [("models", codwaw.MOD + "." + c) for c in classes if c not in DEFAULT_CLASSES]
    items += [("models", codwaw.MOD + "." + c) for c in DEFAULT_CLASSES]
    items += [("models", codwaw.MOD + ".snd_" + n) for n in NATIONS]
    items += [("map", m) for m in codwaw.MAPS if m in maps]
    for z in ZOMBIE_PREBUILD:
        if z in maps:
            items += [("models", codwaw.MOD + "." + zombie_code(z)), ("models", codwaw.MOD + "." + zombie_weapons_code(z)), ("map", z)]
    return items


def pinned_specs(items):
    """loadout specs of the planned weapon packs ('svt.colt.frag', 'snd_russian', 'zm_asylum'): never pruned while pre-build is on"""
    return frozenset(codwaw.split_mod(n)[1] for k, n in items if k == "models" and codwaw.split_mod(n)[1])


def stale_items(cache_dir, items, map_version, weapon_version):
    """comp-conv: the plan items that have a cached pack of an OLDER converter version -> set of items (hub "stale": built once, outdated by an
    update; "missing" = never built). Called before prune_stale deletes those files. A pack of the current version does not count."""
    out = set()
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return out
    for fn in names:
        if not fn.startswith(codwaw.MOD + "-"):
            continue
        if fn.startswith(codwaw.MOD + "-weapons-"):
            m = WEAPON_TAIL.search(fn)
            if not m or not weapon_version or m.group(1) == weapon_version:
                continue
            spec = codwaw.pack_spec(fn)
            item = ("models", codwaw.MOD + ("." + spec if spec else ""))
        else:
            m = MAP_FILE.match(fn)
            if not m or not map_version or m.group(2) == map_version:
                continue
            item = ("map", m.group(1))
        if item in items:
            out.add(item)
    return out


def prune_stale(cache_dir, map_version, weapon_version, log=print):
    """Delete CoD packs of older converter versions: codwaw-<map>-<sha>-<v>.bin with another map version and
    codwaw-weapons-...-<v>.gsm with another weapon version. -> (files, bytes)."""
    n = freed = 0
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return 0, 0
    for fn in names:
        if not fn.startswith(codwaw.MOD + "-"):
            continue
        if fn.startswith(codwaw.MOD + "-weapons-"):
            m = WEAPON_TAIL.search(fn)
            stale = bool(m) and weapon_version and m.group(1) != weapon_version
        else:
            m = MAP_TAIL.search(fn)
            stale = bool(m) and map_version and m.group(1) != map_version
        if not stale:
            continue
        p = os.path.join(cache_dir, fn)
        try:
            sz = os.path.getsize(p)
            os.remove(p)
        except OSError:
            continue
        n += 1
        freed += sz
    if n:
        log(f"codwaw: removed {n} CoD packs of older converter versions ({freed / 1048576:.0f} MB)")
    return n, freed


class Prebuilder:
    """The background queue. get_ctx() -> (index entry, WeaponBuilder, MapConverter) or None (no install / converters yet);
    pause_reason() -> None | "world" (in another game's world) | "live" (a world request goes first)."""

    def __init__(self, cache_dir, get_ctx, pause_reason, log=print, enabled=True, clock=time.monotonic):
        self.cache_dir = cache_dir
        self.get_ctx = get_ctx
        self.pause_reason = pause_reason
        self.log = log
        self.enabled = bool(enabled)
        self.clock = clock
        self.cond = threading.Condition()
        self.done = {}              # (kind, name) -> size in bytes
        self.failed = {}            # (kind, name) -> (clock time, error)
        self.total = 0
        self.current = None         # (kind, name) building now
        self.paused = None
        self.pruned_for = None      # (map version, weapon version) prune_stale ran for
        self.token = None           # comp-preempt: buildprog.CancelToken of the item building now
        self.preempted = 0          # items aborted for a live request (status / tests)
        self.pct_seen_key = None
        self.pct_seen, self.pct_t = None, None      # comp-status: last converter progress seen by public() + when it changed
        self.stale = set()          # comp-conv: plan items that had a pack of an older converter version (found when the converter version changed)
        self.classes = []           # codwaw-clsp: the player's custom class specs (want_classes), first in the plan, pinned

    def want_classes(self, value):
        """codwaw-clsp: the world's '[GSVR-REQ] codclasses=' line (restore + every saved class change): the custom classes' packs are
        built next (after the item running now) and pinned. -> the accepted specs."""
        specs = class_specs(value)
        with self.cond:
            if specs != self.classes:
                self.classes = specs
                self.log(f"codwaw pre-build: {len(specs)} custom class pack(s) of the player first: {', '.join(specs) or '-'}")
            self.cond.notify_all()
        return specs

    # ---- state for status.json / the GUI
    def public(self):
        """status.json "codwaw_prebuild". comp-status adds: stalled_s (seconds without converter progress of the item running now, 0 when
        idle) and state = off | noinst | ready | building | stuck | paused | error | idle - the hub world's single source of truth."""
        with self.cond:
            cur, tok, now = self.current, self.token, self.clock()
            stalled = 0
            if cur is not None and tok is not None:
                p = tok.pct()
                if cur != self.pct_seen_key or p != self.pct_seen:
                    self.pct_seen_key, self.pct_seen, self.pct_t = cur, p, now
                stalled = int(max(0.0, now - (self.pct_t if self.pct_t is not None else now)))
            else:
                self.pct_seen_key, self.pct_seen, self.pct_t = None, None, None
            ready, total, failed = len(self.done), self.total, len(self.failed)
            done = total > 0 and ready >= total
            if not self.enabled:
                state = "off"
            elif total <= 0:
                state = "noinst"
            elif done:
                state = "ready"
            elif cur is not None:
                state = "stuck" if stalled >= STALL_S else "building"
            elif failed:
                state = "error"
            elif self.paused:
                state = "paused"
            else:
                state = "idle"
            return {"enabled": self.enabled, "ready": ready, "total": total, "bytes": int(sum(self.done.values())),
                    "current": (cur[1] if cur else None), "paused": self.paused, "failed": failed,
                    "done": done, "state": state, "stalled_s": stalled,
                    "stale": len([k for k in self.stale if k not in self.done])}

    def preempt(self, kind, name):
        """comp-preempt: a LIVE request (not warm) for (kind, name) arrived. -> "same" (the pre-build builds exactly that item: the
        request waits for it, wait_same), "aborted" (the item running now is killed and requeued: the live build gets the CPU),
        "keep" (the item running is nearly done: it finishes first), "idle" (nothing building)."""
        key = (kind, (name or "").lower())
        with self.cond:
            cur, tok = self.current, self.token
            if cur is None or tok is None:
                return "idle"
            if cur == key:
                return "same"
            pct = tok.pct()
            if pct is not None and pct >= PREEMPT_KEEP_PCT:
                return "keep"
            self.preempted += 1
        tok.cancel()
        self.log(f"codwaw pre-build: {cur[1]} aborted (progress {int(pct) if pct is not None else '?'} %), a live request for {key[1]} goes first; "
                 f"it is built again afterwards")
        return "aborted"

    def wait_same(self, kind, name, timeout=900.0, cancel=None):
        """a live request for the item the pre-build is converting right now: wait for it (then the request is a cache hit). True = waited.
        cancel (comp-preempt): the CancelToken of a WARM request - a live request arriving meanwhile ends the wait at once."""
        key = (kind, (name or "").lower())
        end = self.clock() + timeout
        waited = False
        with self.cond:
            while self.current == key and self.clock() < end and not (cancel is not None and cancel.is_set()):
                waited = True
                self.cond.wait(min(5.0 if cancel is None else 0.25, max(0.05, end - self.clock())))
        return waited

    # ---- one step of the worker (tests drive it directly)
    def step(self):
        """-> "off" | "no-install" | "paused" | "all-ready" | "built" | "cached" | "failed" | "preempted" (what this step did)"""
        if not self.enabled:
            return "off"
        ctx = self.get_ctx()
        if not ctx or ctx[0] is None or ctx[1] is None or ctx[2] is None:
            return "no-install"
        entry, wb, mc = ctx
        with self.cond:
            classes = list(self.classes)
        items = plan(entry, classes)
        wb.pinned = pinned_specs(items)
        vers = (getattr(mc, "version", None), getattr(wb, "version", None))
        if self.pruned_for != vers:
            self.pruned_for = vers
            found = stale_items(self.cache_dir, items, vers[0], vers[1])
            with self.cond:
                self.stale |= found
            prune_stale(self.cache_dir, vers[0], vers[1], self.log)
        now = self.clock()
        with self.cond:
            self.total = len(items)
            for k in [k for k in self.done if k not in items]:
                del self.done[k]
            todo = [it for it in items if it not in self.done and (it not in self.failed or now - self.failed[it][0] >= FAIL_RETRY_S)]
        if not todo:
            with self.cond:
                self.paused = None
            return "all-ready"
        why = self.pause_reason()
        with self.cond:
            self.paused = why
        if why:
            return "paused"
        it = todo[0]
        tok = buildprog.CancelToken()
        with self.cond:
            self.current, self.token = it, tok
        try:
            kind, name = it
            with buildprog.cancel_scope(tok):
                if kind == "models":
                    r = wb.build(self.cache_dir, name, entry["game_root"], log=self.log)
                else:
                    m = entry["maps"][name]
                    r = mc.build(self.cache_dir, codwaw.MOD, name, m["path"], entry["game_root"],
                                 os.path.join(entry["game_root"], m["dir"]), log=self.log)
            with self.cond:
                self.done[it] = int(r.get("size") or 0)
                self.failed.pop(it, None)
            if not r.get("cached"):
                self.log(f"codwaw pre-build: {name} ready ({r.get('size')} bytes in {r.get('seconds')} s), "
                         f"{len(self.done)} of {self.total}")
            return "cached" if r.get("cached") else "built"
        except buildprog.Cancelled:                 # comp-preempt: aborted for a live request - not a failure, the item stays in the plan
            return "preempted"
        except Exception as ex:                     # noqa: BLE001 - one broken pack must not stop the others
            with self.cond:
                self.failed[it] = (self.clock(), str(ex)[:200])
            self.log(f"codwaw pre-build: {it[1]} failed: {ex}")
            return "failed"
        finally:
            with self.cond:
                self.current, self.token = None, None
                self.cond.notify_all()

    def run(self, stop):
        logged = False
        while not stop.is_set():
            r = self.step()
            if r == "preempted":
                stop.wait(IDLE_S)                   # the live request runs now: step() pauses until it is done
                continue
            if r == "built" or r == "cached" or r == "failed":
                if not logged:
                    logged = True
                    self.log(f"codwaw pre-build: {self.total} CoD packs in the background (one at a time, paused in other worlds)")
                continue
            stop.wait(ALL_READY_S if r in ("all-ready", "off") else IDLE_S)
