"""NFSU2 garage PRE-BUILD (companion nfsu2-preload): once the player's Need for Speed Underground 2 install is found, the car pack and the tune pack
of EVERY garage car (nfsu2.GARAGE_CARS = the 29 cars of the world's car lot; ~8.7 MB (nfsu2pack-5 carlook) + ~8.5 MB each, ~500 MB in total) are built in the background, so the
world's garage pool (GsvrNfsGaragePool: all cars in memory, car select / tuning / paint switch without a load) only ever gets cache hits.
Stdlib only. Same rules as codprebuild.py (CoD) - and the same preemption (comp-preempt):

  * ONE build at a time, lowest priority (the converter runs with runtime.low_priority_kwargs, like every build);
  * PAUSE: no new item starts while the player is in the GSVR world of ANOTHER game or while a live request / warm request / the models slot is
    busy (State.nfsu2_pause_reason);
  * PREEMPT: a live models= request for an nfsu2 pack aborts the item running now (converter killed, .tmp removed, item stays in the plan) unless it is
    past PREEMPT_KEEP_PCT; a live request for exactly that item waits for it (wait_same) and is then a cache hit;
  * ORDER: 350z (car, tune) first, then the lot order, car pack then tune pack per car - the order of the world's pool;
  * PINNED: the garage packs are exempt from PackBuilder.prune (PackBuilder.pinned) and are not counted in KEEP, so the 58 packs stay while the
    cache keeps its other 100 (room, tracks, sound sets);
  * OFF: companion --no-nfsu2-prebuild (or --no-prewarm); the world's own requests still build on demand.

status.json "nfsu2_prebuild" = public(): {enabled, ready, total, bytes, current, paused, failed, done, state, stalled_s}."""
import os, threading, time

import buildprog, nfsu2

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
        items += [("car", c), ("tune", c)]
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
                    "stale": len([k for k in self.stale if k not in self.done])}

    def preempt(self, mod):
        """a LIVE nfsu2 request for pack `mod` arrived -> "same" | "aborted" | "keep" | "idle" (see codprebuild.Prebuilder.preempt)"""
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

    def step(self):
        """-> "off" | "no-install" | "paused" | "all-ready" | "built" | "cached" | "failed" | "preempted" (what this step did)"""
        if not self.enabled:
            return "off"
        ctx = self.get_ctx()
        if not ctx or ctx[0] is None or ctx[1] is None:
            return "no-install"
        entry, pb = ctx
        items = plan(entry)
        pb.pinned = pinned_specs(items)
        ver = getattr(pb, "version", None)
        if self.stale_for != ver:
            self.stale_for = ver
            found = stale_items(self.cache_dir, items, ver)
            with self.cond:
                self.stale |= found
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
            with buildprog.cancel_scope(tok):
                r = pb.build(self.cache_dir, mod_of(it), entry["game_root"], log=self.log)
            with self.cond:
                self.done[it] = int(r.get("size") or 0)
                self.failed.pop(it, None)
            if not r.get("cached"):
                self.log(f"nfsu2 pre-build: {mod_of(it)} ready ({r.get('size')} bytes in {r.get('seconds')} s), {len(self.done)} of {self.total}")
            return "cached" if r.get("cached") else "built"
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
            if r in ("built", "cached", "failed"):
                if not logged:
                    logged = True
                    self.log(f"nfsu2 pre-build: {self.total} garage packs in the background (one at a time, paused in other worlds)")
                continue
            stop.wait(ALL_READY_S if r in ("all-ready", "off") else IDLE_S)
