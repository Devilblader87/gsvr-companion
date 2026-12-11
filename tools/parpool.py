"""Deterministic multiprocessing helper for the converter's navigation hot spots (navgen / nodegraph).

The converter is a short-lived subprocess per pack, so one fixed process pool per phase is cheap enough and never lives
longer than the map. Results are returned in INPUT order (``map``), so a parallel run feeds the same sequential merge
code as the single-process path and the written pack cannot change.

Worker count: ``--nav-workers N`` on tools/pack.py, else the environment variable ``GSVR_NAV_WORKERS``, else 1 (the
serial path). A missing permission / a platform without fork / a pickling problem is a SAFE FALLBACK: the same function
runs serially in-process and the pack is still byte-identical.

Liveness: a pooled map is bounded. A worker that dies (crash, ``os._exit``, a failing initializer) can never deliver
its batch, and a wedged batch would otherwise occupy scheduler capacity forever. The pool therefore watches its worker
processes and the completion of the submitted batches; on a dead worker or after ``timeout`` seconds without progress
it TERMINATES and REAPS the pool and re-runs the whole input serially (never a partial merge, never a wrong result).
The first error is reported through ``log`` (and ``error``) but does not fail the pack.

Nothing here imports navgen / nodegraph: the caller supplies a module-level worker function and an initializer that
stores the read-only map data in the worker's globals. On POSIX ``fork`` shares that data copy-on-write; other platforms
pickle it once per worker.
"""
import multiprocessing
import os
import time

ENV = "GSVR_NAV_WORKERS"
DEFAULT = 1
TIMEOUT_ENV = "GSVR_NAV_POOL_TIMEOUT"      # seconds a pooled batch may run without progress before the serial fallback
DEFAULT_TIMEOUT = 120.0                    # generous: a nav chunk is a small slice of one map
POLL_S = 0.25                              # liveness check interval while BLOCKED on the next result (never a sleep between results)


def worker_count(workers=None):
    """Explicit number > env GSVR_NAV_WORKERS > 1; never below 1."""
    if workers is None:
        workers = os.environ.get(ENV, "")
    try:
        n = int(workers)
    except (TypeError, ValueError):
        n = DEFAULT
    return max(1, n)


def task_timeout(timeout=None):
    """Explicit seconds > env GSVR_NAV_POOL_TIMEOUT > DEFAULT_TIMEOUT; a non-positive / unreadable value -> default."""
    if timeout is None:
        timeout = os.environ.get(TIMEOUT_ENV, "")
    try:
        t = float(timeout)
    except (TypeError, ValueError):
        t = DEFAULT_TIMEOUT
    return t if t > 0 else DEFAULT_TIMEOUT


def _context():
    """fork where it exists (cheap copy-on-write of the map data); the platform default otherwise."""
    if hasattr(os, "fork"):
        try:
            return multiprocessing.get_context("fork")
        except (ValueError, AttributeError):        # pragma: no cover - a platform without a fork context
            pass
    return multiprocessing.get_context()


def _run_chunk(fn, chunk):
    """One pooled batch: the caller's worker function applied to every item, in input order."""
    return [fn(x) for x in chunk]


class WorkerPool:
    """A deterministic ordered map over N processes; serial when N is 1 or the pool cannot start.

    initializer(*initargs) is called once per worker (and once in the parent on the serial / fallback path), so the
    worker function may read module globals. `pooled` says whether the last map really ran on child processes - a
    caller that needs a counter from the worker copy (e.g. trace count) only adds it when pooled is True.

    `timeout` (seconds) bounds a batch: no task completion for that long aborts the pool and reruns serially. A worker
    process dying at any point does the same, immediately. Both paths terminate + reap the children first, so no idle
    or wedged process outlives the map (background scheduler slots stay free).
    """

    def __init__(self, workers=None, initializer=None, initargs=(), log=None, timeout=None):
        self.log = log
        self.initializer, self.initargs = initializer, initargs
        self.n = worker_count(workers)
        self.timeout = task_timeout(timeout)
        self.pool = None
        self.pooled = False
        self.error = ""
        self._inited = False
        self._procs = []                           # worker processes as started; used to notice an unexpected death
        if self.n > 1:
            try:
                self.pool = _context().Pool(self.n, initializer=initializer, initargs=initargs)
                self._procs = list(getattr(self.pool, "_pool", ()))
            except Exception as ex:                 # noqa: BLE001 - a pool is an optimisation only
                self._fail(ex)
                self.pool = None
        if self.pool is None and initializer is not None:
            initializer(*initargs)
            self._inited = True

    def _fail(self, ex):
        self.error = "%s: %s" % (type(ex).__name__, str(ex)[:160])
        self.pooled = False
        if self.log is not None:
            try:
                self.log("nav workers: %s - falling back to one process (same output)" % self.error)
            except Exception:                       # noqa: BLE001
                pass

    def _check_workers(self):
        """Raise when a worker process died: its queued batch will never come back and the pool only respawns workers."""
        dead = [p for p in self._procs if not p.is_alive()]
        if dead:
            code = ", ".join(str(getattr(p, "exitcode", None)) for p in dead)
            raise RuntimeError("worker process died (exitcode %s)" % code)

    def _map_pooled(self, fn, chunks):
        """Bounded ordered map over explicit chunks: returns flat results or raises (dead worker / stall / worker error).

        Blocks on the next result in input order (AsyncResult.wait wakes the moment it is ready). The old loop slept
        POLL_S = 50 ms whenever nothing was ready, i.e. at least once per map() call: navgen's flood calls map() once per
        16-node window (~1,700 windows on a big map), which made 4 workers 4.4x SLOWER than one process (measured
        2026-12-10: 20.8 s -> 90.7 s). POLL_S is now only the interval of the liveness / stall check while blocked."""
        pool = self.pool
        jobs = [pool.apply_async(_run_chunk, (fn, chunk)) for chunk in chunks]
        self._check_workers()                       # fail fast when every worker already died (e.g. initializer error)
        results = [None] * len(jobs)
        last = time.monotonic()
        seen = 0                                    # finished batches at the last stall check (any batch finishing is progress)
        step = min(POLL_S, self.timeout)
        for i, job in enumerate(jobs):
            while True:
                job.wait(step)
                if job.ready():
                    results[i] = job.get(0)         # re-raises a worker error -> serial fallback in map()
                    break
                self._check_workers()
                now = time.monotonic()
                n = i + sum(1 for j in jobs[i:] if j.ready())
                if n > seen:
                    seen, last = n, now
                elif now - last > self.timeout:
                    raise RuntimeError("no pooled batch finished for %.1fs" % (now - last))
        return [x for chunk in results for x in chunk]

    def _stop(self, pool):
        """Terminate + reap a pool (never close/join only: outstanding batches must not keep running)."""
        if pool is not None:
            try:
                pool.terminate()
            except Exception:                       # noqa: BLE001
                pass
            try:
                pool.join()
            except Exception:                       # noqa: BLE001
                pass
        for p in list(self._procs):                 # explicit reaping: a wedged child must not linger
            try:
                if p.is_alive():
                    p.terminate()
                p.join(2.0)
                if p.is_alive():
                    p.kill()
                    p.join(2.0)
            except Exception:                       # noqa: BLE001
                pass
        self._procs = []

    def map(self, fn, items):
        items = list(items)
        if not items:
            return []
        if self.pool is None:
            self.pooled = False
            return [fn(x) for x in items]
        chunksize = max(1, len(items) // (self.n * 8))
        chunks = [items[i:i + chunksize] for i in range(0, len(items), chunksize)]
        try:
            out = self._map_pooled(fn, chunks)
            self.pooled = True
            return out
        except Exception as ex:                     # noqa: BLE001 - fall back, never a wrong result
            self._fail(ex)
            pool, self.pool = self.pool, None
            self._stop(pool)
            if self.initializer is not None and not self._inited:        # the parent never ran the initializer yet
                self.initializer(*self.initargs)                         # a failing initializer fails here, loudly
                self._inited = True
            self.pooled = False
            return [fn(x) for x in items]

    def close(self):
        if self.pool is not None:
            pool, self.pool = self.pool, None
            try:
                pool.close()
                pool.join()
            except Exception:                       # noqa: BLE001
                pass
            self._stop(pool)                        # no-op reaping when close/join already finished the children

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def map_ordered(fn, items, workers=None, initializer=None, initargs=(), log=None, timeout=None):
    """Convenience wrapper: one WorkerPool, input-order results, serial fallback."""
    with WorkerPool(workers, initializer, initargs, log, timeout) as wp:
        return wp.map(fn, items)
