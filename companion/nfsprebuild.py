"""NFSU2 garage PRE-BUILD (companion nfsu2-preload): once the player's Need for Speed Underground 2 install is found, the car pack and the tune pack
of EVERY garage car (nfsu2.GARAGE_CARS = the 29 cars of the world's car lot; ~8.7 MB (nfsu2pack-5 carlook) + ~8.5 MB each, ~500 MB in total) are built in the background, so the
world's garage pool (GsvrNfsGaragePool: all cars in memory, car select / tuning / paint switch without a load) only ever gets cache hits.
Stdlib only. Same rules as the plug-in pre-builds (plugins.py) - and the same preemption (comp-preempt):

  * ONE build at a time, lowest priority (the converter runs with runtime.low_priority_kwargs, like every build);
  * PAUSE: no new item starts while the player is in the GSVR world of ANOTHER game or while a live request / warm request / the models slot is
    busy (State.nfsu2_pause_reason);
  * PREEMPT: a live models= request for an nfsu2 pack aborts the item running now (converter killed, .tmp removed, item stays in the plan) unless it is
    past PREEMPT_KEEP_PCT; a live request for exactly that item waits for it (wait_same) and is then a cache hit;
  * ORDER: 350z (car, tune) first, then the lot order, car pack then tune pack per car - the order of the world's pool;
  * PINNED: the garage packs are exempt from PackBuilder.prune (PackBuilder.pinned) and are not counted in a kind budget, so the 58 packs stay
    while rooms, tracks, sound sets and the event catalogue have their own prune rules (nfsu2.KIND_BUDGET_GB / ALWAYS_PINNED_KINDS);
  * OFF: companion --no-nfsu2-prebuild (or --no-prewarm); the world's own requests still build on demand.

The TRACK pre-build (TrackPrebuilder, nfsu2-tracks) is the second, even lower priority queue: while the player is IN the NFSU2 world (the world
has no worlds.WORLDS row yet, so any allowed unregistered world counts), no models request is pending and play=0, it builds the missing
nfsu2.track.<route> packs of the event catalogue one at a time (~8 MB each, 1-3 min each). A models request or play=1 stops the running
converter at once (CancelToken, .tmp removed); the item stays in the plan and is retried when the world is idle again. Packs that are
already cached (same install fingerprint + converter version) are skipped without a converter run. The queue order is the cached event
catalogue (nfsu2.events.all -> route ids), else the index / install route order.

status.json "nfsu2_prebuild" = public(): {enabled, ready, total, bytes, current, paused, failed, done, state, stalled_s}
(the track pre-build below adds "tracks" to that object, and "nfsu2_track_prebuild" with its own {done, total, current})."""
import os, threading, time

import buildprog, buildsched, nfsu2, prebuildmemo

FAIL_RETRY_S = 1800.0
IDLE_S = 2.0
STALL_S = 900.0
PREEMPT_KEEP_PCT = 70.0
ALL_READY_S = 60.0
FIRST = "350z"


def plan(entry):
    """index entry of nfsu2 -> [(kind, ident)] in build order: car then tune pack of every garage car the install has (350z first)."""
    have = set((entry or {}).get("cars") or ())
    cars = [c for c in nfsu2.GARAGE_CARS if c in have]
    if FIRST in cars:
        cars.remove(FIRST)
        cars.insert(0, FIRST)
    items = []
    for c in cars:
        items += [it for it in nfsu2.car_jobs(entry) if it[1] == c]
    return items


def pinned_specs(items):
    return frozenset(items)


def stale_items(cache_dir, items, version):
    """comp-conv: plan items (kind, ident) that have a cached pack of an OLDER converter version (nfsu2.PackBuilder.version) -> set (hub "stale")."""
    out = set()
    try:
        names = os.listdir(cache_dir)
    except OSError:
        return out
    for fn in names:
        m = nfsu2.PACK_FILE.match(fn)
        if not m or not version or m.group(3) == version or m.group(3).startswith(version + "-"):
            continue
        if (m.group(1), m.group(2)) in items:
            out.add((m.group(1), m.group(2)))
    return out


def mod_of(item):
    return "%s.%s.%s" % (nfsu2.MOD, item[0], item[1])


class Prebuilder:
    """get_ctx() -> (index entry, PackBuilder) or None; pause_reason() -> None | "world" | "live"."""

    def __init__(self, cache_dir, get_ctx, pause_reason, log=print, enabled=True, clock=time.monotonic):
        self.cache_dir, self.get_ctx, self.pause_reason, self.log = cache_dir, get_ctx, pause_reason, log
        self.enabled = bool(enabled)
        self.clock = clock
        self.cond = threading.Condition()
        self.done, self.failed = {}, {}
        self.skipped = {}
        self.stale = set()                          # comp-conv: items that had a pack of an older converter version
        self.stale_for = None                       # converter version stale_items ran for
        self.total = 0
        self.current, self.token, self.paused = None, None, None
        self.preempted = 0
        self.pct_seen_key = self.pct_seen = self.pct_t = None

    def public(self):
        with self.cond:
            cur, tok, now = self.current, self.token, self.clock()
            stalled = 0
            if cur is not None and tok is not None:
                p = tok.pct()
                if cur != self.pct_seen_key or p != self.pct_seen:
                    self.pct_seen_key, self.pct_seen, self.pct_t = cur, p, now
                stalled = int(max(0.0, now - (self.pct_t if self.pct_t is not None else now)))
            else:
                self.pct_seen_key = self.pct_seen = self.pct_t = None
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
                    "current": (mod_of(cur) if cur else None), "paused": self.paused, "failed": failed,
                    "done": done, "state": state, "stalled_s": stalled,
                    "skipped": {mod_of(k): v for k, v in self.skipped.items()},
                    "stale": len([k for k in self.stale if k not in self.done])}

    def preempt(self, mod):
        """a LIVE nfsu2 request for pack `mod` arrived -> "same" | "aborted" | "keep" | "idle" (see the plug-in pre-builds' preempt)"""
        mod = (mod or "").lower()
        with self.cond:
            cur, tok = self.current, self.token
            if cur is None or tok is None:
                return "idle"
            if mod_of(cur) == mod:
                return "same"
            pct = tok.pct()
            if pct is not None and pct >= PREEMPT_KEEP_PCT:
                return "keep"
            self.preempted += 1
        tok.cancel()
        self.log(f"nfsu2 pre-build: {mod_of(cur)} aborted (progress {int(pct) if pct is not None else '?'} %), a live request for {mod} goes first")
        return "aborted"

    def wait_same(self, mod, timeout=900.0, cancel=None):
        """a live / warm request for the pack the pre-build converts right now: wait (then it is a cache hit). True = waited."""
        mod = (mod or "").lower()
        end = self.clock() + timeout
        waited = False
        with self.cond:
            while self.current is not None and mod_of(self.current) == mod and self.clock() < end and not (cancel is not None and cancel.is_set()):
                waited = True
                self.cond.wait(min(5.0 if cancel is None else 0.25, max(0.05, end - self.clock())))
        return waited

    def failure_rows(self):
        """remembered failures -> [{"name": "nfsu2.car.350z", "reason": ...}] for status.json game_progress (no paths)."""
        with self.cond:
            return [{"name": mod_of(it) if isinstance(it, tuple) else str(it), "reason": str(r[1])[:200]}
                    for it, r in self.failed.items()]

    def pause(self):
        """Games overview Pause: stop the running background item (it stays first in the plan) and let step() see the pause reason."""
        with self.cond:
            tok = self.token
        if tok is not None:
            tok.cancel()

    def step(self):
        """-> "off" | "no-install" | "paused" | "all-ready" | "built" | "cached" | "failed" | "preempted" (what this step did)"""
        if not self.enabled:
            return "off"
        ctx = self.get_ctx()
        if not ctx or ctx[0] is None or ctx[1] is None:
            return "no-install"
        entry, pb = ctx
        items = plan(entry)
        pin = getattr(pb, "pin", None)
        if callable(pin):
            pin(items)                                  # nfsu2-prune: union, the track / tile pre-builds pin to the same builder
        else:
            pb.pinned = pinned_specs(items)
        ver = getattr(pb, "version", None)
        if self.stale_for != ver:
            self.stale_for = ver
            found = stale_items(self.cache_dir, items, ver)
            with self.cond:
                self.stale |= found
        now = self.clock()
        with self.cond:
            self.total = len([it for it in items if it not in self.skipped])
            for k in [k for k in self.done if k not in items]:
                del self.done[k]
            todo = [it for it in items if it not in self.done and it not in self.skipped and (it not in self.failed or now - self.failed[it][0] >= FAIL_RETRY_S)]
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
            with buildprog.cancel_scope(tok), buildsched.SCHED.scope(buildsched.BG, nfsu2.MOD):       # comp-scheduler: P3 in the NFSU2 world, else P4 (idle only)
                r = pb.build(self.cache_dir, mod_of(it), entry["game_root"], log=self.log)
            with self.cond:
                self.done[it] = int(r.get("size") or 0)
                self.failed.pop(it, None)
            if not r.get("cached"):
                self.log(f"nfsu2 pre-build: {mod_of(it)} ready ({r.get('size')} bytes in {r.get('seconds')} s), {len(self.done)} of {self.total}")
            return "cached" if r.get("cached") else "built"
        except buildprog.NotApplicable as ex:
            with self.cond:
                self.skipped[it] = str(ex)
                self.failed.pop(it, None)
                self.total = len([x for x in items if x not in self.skipped])
            self.log(f"nfsu2 pre-build: {mod_of(it)} not applicable: {ex}")
            return "skipped"
        except buildprog.Cancelled:
            return "preempted"
        except Exception as ex:                     # noqa: BLE001 - one broken pack must not stop the others
            with self.cond:
                self.failed[it] = (self.clock(), str(ex)[:200])
            self.log(f"nfsu2 pre-build: {mod_of(it)} failed: {ex}")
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
                stop.wait(IDLE_S)
                continue
            if r in ("built", "cached", "failed", "skipped"):
                if not logged:
                    logged = True
                    self.log(f"nfsu2 pre-build: {self.total} garage packs in the background (one at a time, paused in other worlds)")
                continue
            stop.wait(ALL_READY_S if r in ("all-ready", "off") else IDLE_S)


class TrackPrebuilder:
    """nfsu2-tracks: the missing nfsu2.track.<route> packs in the background - only in the NFSU2 world, one at a time, lowest priority.
    get_ctx() -> (index entry, PackBuilder) or None; pause_reason() -> None | "world" | "play" | "live" (State.nfsu2_track_pause_reason).
    stop() aborts the converter running now (a models request / play=1): nothing is lost, the item stays first in the queue."""

    def __init__(self, cache_dir, get_ctx, pause_reason, log=print, enabled=True, clock=time.monotonic, ids=None, cached=None):
        self.cache_dir, self.get_ctx, self.pause_reason, self.log = cache_dir, get_ctx, pause_reason, log
        self.enabled = bool(enabled)
        self.clock = clock
        self.ids = ids or (lambda entry, cache_dir, version: nfsu2.track_ids(entry, cache_dir, version))
        self.cached = cached or self._cached_size
        self.cond = threading.Condition()
        self.done, self.failed = {}, {}
        self.total = 0
        self.current, self.token, self.paused = None, None, None
        self.stopped = 0
        self.epoch = 0                              # stop() count: a stop that lands between "no pause reason" and "build starts" still cancels
        self.pct_seen_key = self.pct_seen = self.pct_t = None
        self.wanted = []                            # track ids the player is about to race (highlighted / selected in the garage, career stage): built first

    def want(self, ident):
        """a track id the world announced (event highlighted / selected in the garage): it goes to the front of the queue. Returns True when it was new / moved."""
        ident = str(ident).lower()
        if not nfsu2.TRACK_ID.match(ident):
            return False
        with self.cond:
            if self.wanted[:1] == [ident]:
                return False
            if ident in self.wanted:
                self.wanted.remove(ident)
            self.wanted.insert(0, ident)
            del self.wanted[8:]
            self.cond.notify_all()
        return True

    def wait_same(self, mod, timeout=900.0, cancel=None):
        """a live request for the track this pre-build converts RIGHT NOW: wait for it (then the request is a cache hit) instead of converting it a second time.
        True = waited. A live request for any other pack does NOT touch the background build (both run)."""
        with self.cond:
            if self.current is None or mod_of(("track", self.current)) != mod:
                return False
            end = self.clock() + timeout
            while self.current is not None and mod_of(("track", self.current)) == mod and self.clock() < end:
                if cancel is not None and cancel.is_set():
                    break
                self.cond.wait(1.0)
        return True

    def public(self):
        with self.cond:
            cur, tok, now = self.current, self.token, self.clock()
            stalled = 0
            if cur is not None and tok is not None:
                p = tok.pct()
                if cur != self.pct_seen_key or p != self.pct_seen:
                    self.pct_seen_key, self.pct_seen, self.pct_t = cur, p, now
                stalled = int(max(0.0, now - (self.pct_t if self.pct_t is not None else now)))
            else:
                self.pct_seen_key = self.pct_seen = self.pct_t = None
            done, total, failed = len(self.done), self.total, len(self.failed)
            if not self.enabled:
                state = "off"
            elif total <= 0:
                state = "noinst"
            elif done >= total:
                state = "ready"
            elif cur is not None:
                state = "stuck" if stalled >= STALL_S else "building"
            elif failed:
                state = "error"
            elif self.paused:
                state = "paused"
            else:
                state = "idle"
            return {"enabled": self.enabled, "done": done, "ready": done, "total": total, "bytes": int(sum(self.done.values())),
                    "current": (mod_of(("track", cur)) if cur else None), "paused": self.paused, "failed": failed,
                    "state": state, "stalled_s": stalled, "stopped": self.stopped}

    def stop(self, why="request"):
        """abort the track converter running now (models request / play=1 / leave the world); True = a build was stopped"""
        with self.cond:
            self.epoch += 1
            cur, tok = self.current, self.token
            if cur is None or tok is None:
                return False
            self.stopped += 1
        tok.cancel()
        self.log(f"nfsu2 track pre-build: {mod_of(('track', cur))} stopped ({why}), it stays first in the queue")
        return True

    def _memo(self, entry, pb):
        """FailureMemo of the converter version (prebuildmemo, shared file with the tile pre-build); None when the builder has no version"""
        v = getattr(pb, "version", None)
        if not v or not self.cache_dir:
            return None
        return prebuildmemo.memo_for(self.cache_dir, v, log=self.log)

    def _cached_size(self, pb, entry, ident):
        """size of the cached pack of this track (same input fingerprint + converter version), None when it must be built. A corrupt
        pack is not skipped: build() rejects + replaces it."""
        fn = getattr(pb, "cache_path", None)
        if fn is None:
            return None
        try:
            p = fn(self.cache_dir, mod_of(("track", ident)), entry.get("game_root"))
        except Exception:                           # noqa: BLE001 - a missing input file is build()'s job (it fails with a message)
            return None
        if not p or not os.path.isfile(p):
            return None
        try:
            return nfsu2.validate_pack(p)
        except RuntimeError:
            return None

    def failure_rows(self):
        """remembered track failures -> [{"name": "nfsu2.track.c4301", "reason": ...}] for status.json game_progress."""
        with self.cond:
            return [{"name": mod_of(("track", it)) if it != "*" else "track catalogue", "reason": str(r[1])[:200]}
                    for it, r in self.failed.items()]

    def step(self):
        """-> "off" | "no-install" | "paused" | "all-ready" | "built" | "cached" | "stopped" | "failed" (what this step did)"""
        if not self.enabled:
            return "off"
        with self.cond:
            epoch = self.epoch
        ctx = self.get_ctx()
        if not ctx or ctx[0] is None or ctx[1] is None:
            return "no-install"
        entry, pb = ctx
        try:
            ids = list(self.ids(entry, self.cache_dir, getattr(pb, "version", None)) or ())
        except Exception as ex:                     # noqa: BLE001 - the converter / a broken file must not kill the thread
            with self.cond:
                self.failed["*"] = (self.clock(), str(ex)[:200])
            self.log(f"nfsu2 track pre-build: no track list: {ex}")
            return "failed"
        items = [i for i in dict.fromkeys(str(t).lower() for t in ids) if nfsu2.TRACK_ID.match(i)]
        pin = getattr(pb, "pin", None)
        if callable(pin):
            pin([("track", it) for it in items])       # nfsu2-prune: the pre-build never evicts a track it targets (all 105 when it targets all)
        now = self.clock()
        with self.cond:
            self.total = len(items)
            self.failed.pop("*", None)
            for k in [k for k in self.done if k not in items]:
                del self.done[k]
            for k in [k for k in self.failed if k != "*" and k not in items]:
                del self.failed[k]
            memo = self._memo(entry, pb)
            for it in items:                          # failed with THIS converter version: never retried (a converter update retries once)
                if memo is not None and memo.failed("nfsu2.track." + it) and it not in self.done:
                    self.failed.setdefault(it, (now, memo.error("nfsu2.track." + it)))
            todo = [it for it in items if it not in self.done and (memo is None or not memo.failed("nfsu2.track." + it))
                    and (it not in self.failed or now - self.failed[it][0] >= FAIL_RETRY_S)]
            todo.sort(key=lambda it: (self.wanted.index(it) if it in self.wanted else len(self.wanted)))       # stable: announced tracks first, then the catalogue order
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
        size = self.cached(pb, entry, it)
        if size is not None:                        # nfsu2-tracks: already cached (skip cached): no converter run
            with self.cond:
                self.done[it] = int(size)
                self.failed.pop(it, None)
            return "cached"
        tok = buildprog.CancelToken()
        with self.cond:
            self.current, self.token = it, tok
            stale = self.epoch != epoch                   # a request / play=1 arrived while this item was picked
        if stale:
            tok.cancel()
        try:
            with buildprog.cancel_scope(tok), buildsched.SCHED.scope(buildsched.BG, nfsu2.MOD):
                r = pb.build(self.cache_dir, mod_of(("track", it)), entry["game_root"], log=self.log)
            with self.cond:
                self.done[it] = int(r.get("size") or 0)
                self.failed.pop(it, None)
            memo = self._memo(entry, pb)
            if memo is not None:
                memo.clear("nfsu2.track." + it)
            if not r.get("cached"):
                self.log(f"nfsu2 track pre-build: nfsu2.track.{it} ready ({r.get('size')} bytes in {r.get('seconds')} s), "
                         f"{len(self.done)} of {self.total}")
            return "cached" if r.get("cached") else "built"
        except buildprog.Cancelled:
            return "stopped"
        except Exception as ex:                     # noqa: BLE001 - one broken track must not stop the others
            with self.cond:
                self.failed[it] = (self.clock(), str(ex)[:200])
            memo = self._memo(entry, pb)
            if memo is None or memo.record("nfsu2.track." + it, ex):       # one log line per spec, not one per retry cycle
                self.log(f"nfsu2 track pre-build: nfsu2.track.{it} failed: {ex} (not retried until the converter changes)")
            return "failed"
        finally:
            with self.cond:
                self.current, self.token = None, None
                self.cond.notify_all()

    def run(self, stop):
        logged = False
        while not stop.is_set():
            r = self.step()
            if r in ("built", "cached", "stopped"):
                if not logged and r == "built":
                    logged = True
                    self.log(f"nfsu2 track pre-build: {self.total} track packs in the background (one at a time, only in the NFSU2 world)")
                continue
            stop.wait(ALL_READY_S if r in ("all-ready", "off") else IDLE_S)
