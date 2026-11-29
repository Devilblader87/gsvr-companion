"""Call of Duty: World at War PRE-BUILD (companion 0.9.66-cod8): once the player's CoD install is found, every pack the CoD world asks
for is built in the background, so a first match / class change / map vote / zombie game is a cache hit instead of a 1-2 minute wait.
Stdlib only. Same rules as the RO / ROSE background prebuild (rosebuild.py) and the model prewarm (companion.models_worker):

  * ONE build at a time, at the lowest priority (the converters run with runtime.low_priority_kwargs, like every build);
  * PAUSE: no new item starts while the player is in the GSVR world of ANOTHER game (State.pause_background, the owner's laptop rule)
    or while a live request of a world is pending / building (map slots current / next, the models slot). The item already running
    finishes (like rosebuild: "the new request runs next"); a live request for exactly that item waits for it (wait_same) and is then a
    cache hit instead of a second converter on the same cache file;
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

import codwaw

# classTable.csv default classes (GsvrCodCac.DefaultText) -> the catalogue codes of GsvrCodClass.LoadoutModOf (primary, secondary,
# lethal, tactical; flare / tabun are gear-only codes the world leaves out); test_codprebuild re-derives them from the world source
DEFAULT_CLASSES = ("svt.colt.frag", "tom.colt.frag", "t99l.nam.frag", "sg.wal.stk", "sprs.colt.frag.smk")
NATIONS = ("russian", "german", "marines", "japanese")
ZOMBIE_PREBUILD = ("nazi_zombie_asylum", "nazi_zombie_sumpf")   # zombie maps the world plays (GsvrCodZombies ZOMBIE MAP: Verrueckt, Shi No Numa; cod10)
FAIL_RETRY_S = 1800.0                           # a failed item is tried again after this long
IDLE_S = 2.0                                    # paused / nothing to do: look again after this long
ALL_READY_S = 60.0                              # everything ready: re-check the plan (index rescans, new converter) this often
MAP_TAIL = re.compile(r"-(v-[0-9a-f]{12})\.bin$")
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
        with self.cond:
            cur = self.current
            return {"enabled": self.enabled, "ready": len(self.done), "total": self.total, "bytes": int(sum(self.done.values())),
                    "current": (cur[1] if cur else None), "paused": self.paused, "failed": len(self.failed),
                    "done": self.total > 0 and len(self.done) >= self.total}

    def wait_same(self, kind, name, timeout=900.0):
        """a live request for the item the pre-build is converting right now: wait for it (then the request is a cache hit). True = waited."""
        key = (kind, (name or "").lower())
        end = self.clock() + timeout
        waited = False
        with self.cond:
            while self.current == key and self.clock() < end:
                waited = True
                self.cond.wait(min(5.0, max(0.05, end - self.clock())))
        return waited

    # ---- one step of the worker (tests drive it directly)
    def step(self):
        """-> "off" | "no-install" | "paused" | "all-ready" | "built" | "cached" | "failed" (what this step did)"""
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
        with self.cond:
            self.current = it
        try:
            kind, name = it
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
        except Exception as ex:                     # noqa: BLE001 - one broken pack must not stop the others
            with self.cond:
                self.failed[it] = (self.clock(), str(ex)[:200])
            self.log(f"codwaw pre-build: {it[1]} failed: {ex}")
            return "failed"
        finally:
            with self.cond:
                self.current = None
                self.cond.notify_all()

    def run(self, stop):
        logged = False
        while not stop.is_set():
            r = self.step()
            if r == "built" or r == "cached" or r == "failed":
                if not logged:
                    logged = True
                    self.log(f"codwaw pre-build: {self.total} CoD packs in the background (one at a time, paused in other worlds)")
                continue
            stop.wait(ALL_READY_S if r in ("all-ready", "off") else IDLE_S)
