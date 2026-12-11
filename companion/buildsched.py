"""Central build scheduler (comp-scheduler, 2026-12-03). EVERY converter subprocess of the companion goes through it:
buildprog.run() (map / models / hologram / WC3 / NFSU2 / HL prewarm) and rosebuild's child process (ROSE / RO) call begin() before the
converter starts, attach() once it runs and finish() when it ends. A cache hit never starts a converter, so it never reaches the scheduler and
can never stop a background job (a 0.01 s hit pauses nothing).

Priorities (what a job is, set by the producer with scope(kind, game); the effective number is computed from the CURRENT world):
  P1 "live"  what the current world needs now (map= / models= / rose= / ro= / holo=, an unlabelled run). Admitted at once; when it starts its
             converter and the cap is exceeded, worse jobs are PAUSED (SIGSTOP / NtSuspendProcess) and resumed afterwards - progress is never lost.
             A NEWER live request supersedes an older one: the older job is paused (process jobs) or asked to stop at its next checkpoint
             (in-process jobs, attach_inproc + checkpoint), so a live request never waits behind a stale one.
  P2 "hint"  what the current world needs next: next=, warm=1 models (next music track), nfstrack=, hub portal prewarm=.
  P3 "bg" of the selected game (the remaining packs): no new start while its world is active or a live request is queued;
             otherwise throttled with a pause between jobs while VRChat is busy.
  P4 "bg" of any OTHER game: only when idle (VRChat not running, or the player is in the hub) and only for games the player owns,
             most / last played game first.
Worker limit (comp-parallel, 2026-12-04; comp-pool 2026-12-07): while VRChat is NOT running and the PC is idle, every
background build of every game (pre-convert plan, NFS garage / tracks / tiles) shares one pool:
   workers = min(scheduler worker rule, BG_WORKERS_MAX = 4)      (1 while a VR world / play= runs, 2 under 16 GB RAM)
The worker rule itself is max(1, min(cpu_count - 2, free_RAM_GB / 1.5, 6)). While VRChat runs (outside the hub), a play=
heartbeat is valid, RAM is low / unknown or CPU is unknown: 1 worker (the old behaviour). The limit is re-read every 30 s
(WorkerRule) and it is an ADMISSION limit: when it falls, running converters finish, no new job starts above it. A P1 job may
still pause worse jobs while it is the one that is waited for (as before).
The per-child memory cap (runtime.limit_child_memory) stays where it was: buildprog.run applies it to every child.

World changes (live-progress, 2026-12-05): set_world() is called when the VRChat world changes. Jobs of the PREVIOUS world are demoted to
background and paused (process: SIGSTOP / NtSuspendProcess; in-process converter: it stops at its next checkpoint()), so the current
world's live request gets the single converter slot while VRChat runs. The demoted build resumes later - nothing is lost. An in-process
converter (unitygame.CompanionBuilder) registers with begin() + attach_inproc(); its progress callback and conversion loops call checkpoint().
Live request receipts are tracked by (kind, spec, req), before the worker takes them. After 10 s without a converter start,
the watchdog publishes a warning in status.json sched.warnings and the decision log; cache hits / errors retire the receipt.

Every decision is one log line + the last ones in status.json "sched":
  sched: P1 nfsu2.track.a4122 (live) preempts P3 ro.prt_fild05 (paused 34%)
Stdlib only. Disabled (a pass-through) until configure() gives it an environment, so tools / tests that call buildprog.run are unchanged."""
import convert_speed
import contextlib, math, os, signal, subprocess, sys, threading, time

P1, P2, P3, P4 = 1, 2, 3, 4
LIVE, HINT, BG = "live", "hint", "bg"
KIND_NAMES = {LIVE: "live", HINT: "hint", BG: "bg"}
CAP_PLAYING = 1
MAX_WORKERS = 6             # never more converter subprocesses than this, whatever the CPU / RAM say
CPU_RESERVE = 2             # leave two cores for VRChat / the companion itself
RAM_PER_WORKER_GB = 1.5     # free RAM one converter may use (a city tile / track peaks around 0.9 GB)
BG_WORKERS_MAX = 4          # comp-pool: the shared background pool never exceeds four builds ...
BG_SMALL_RAM_GB = 16.0      # ... and at most two on a machine with less than 16 GB installed RAM
WORKER_TTL_S = 30.0         # re-read cpu / free RAM / VRChat this often
P3_GAP_S = 3.0              # throttle: pause between two P3 starts while VRChat is busy (not idle)
POLL_S = 0.25               # a waiting begin() re-evaluates this often (idle / play state change without an event)
LIVE_START_TIMEOUT_S = 10.0
LOG_KEEP = 12               # last decisions kept for status.json

WAITING, RUNNING, PAUSED, DONE = "waiting", "running", "paused", "done"

HL_MODS = ("valve", "gearbox", "bshift", "svencoop", "ricochet", "dmc")


def game_id(mod):
    """mod / pack name -> game id of the scheduler: 'nfsu2.track.x' -> nfsu2, HL family -> hl, cstrike -> cs"""
    m = (mod or "").lower().split(".", 1)[0].split("-", 1)[0].split("@", 1)[0]
    if m in HL_MODS:
        return "hl"
    if m == "cstrike":
        return "cs"
    return m or "?"


def job_id(job):
    """buildprog.Job -> 'nfsu2.track.a4122' / 'cstrike.de_dust2' (stable, readable)"""
    mod = (getattr(job, "mod", "") or "").lower()
    name = (getattr(job, "name", "") or "").lower().replace(" ", ".")
    return (mod + "." + name).strip(".") or "converter"


# ---- process pause / resume ----------------------------------------------------------------------------------------------
class ProcPauser:
    """SIGSTOP / SIGCONT (the whole process group when the child leads one: its bake pool stops too); Windows: NtSuspendProcess / NtResumeProcess"""

    def pause(self, proc):
        return self._sig(proc, "stop")

    def resume(self, proc):
        return self._sig(proc, "cont")

    @staticmethod
    def _sig(proc, what):
        try:
            if sys.platform == "win32":
                import ctypes
                fn = getattr(ctypes.WinDLL("ntdll"), "NtSuspendProcess" if what == "stop" else "NtResumeProcess")
                return fn(ctypes.c_void_p(int(proc._handle))) == 0
            sig = signal.SIGSTOP if what == "stop" else signal.SIGCONT
            try:
                if os.getpgid(proc.pid) == proc.pid:
                    os.killpg(proc.pid, sig)
                    return True
            except OSError:
                pass
            os.kill(proc.pid, sig)
            return True
        except Exception:                                   # noqa: BLE001 - a failed pause only means "this job cannot be paused"
            return False


# ---- environment --------------------------------------------------------------------------------------------------------
class Env:
    """what the scheduler needs to know about the player; the companion supplies the real one (State), tests a fake.
    playing() = play=1 heartbeat valid; idle() = not playing and (VRChat not running or the player is in the hub);
    game_now() = game id of the current world (None: no world); owned(game); rank(game) = order of P4 games (lower = played more / later).
    workers() = the current worker limit (WorkerRule); the companion supplies it, a test may pin it, None = 1 (old behaviour)."""

    def __init__(self, playing=None, idle=None, game_now=None, owned=None, rank=None, workers=None, world=None, ram_total=None, speed=None, loading=None):
        self.speed = speed
        self.loading = loading or (lambda: False)   # callable -> the current world announced '[GSVR-LOAD] state=loading' and has not completed yet (universal convention)
        self.playing = playing or (lambda: False)
        self.idle = idle or (lambda: False)
        self.game_now = game_now or (lambda: None)
        self.owned = owned or (lambda game: True)
        self.rank = rank or (lambda game: 0)
        self.workers = workers                      # callable -> current worker limit (WorkerRule in the companion); None = 1
        self.world = world or (lambda: None)        # callable -> current world key (worlds.WORLDS key; None when no allowed world)
        self.ram_total = ram_total                  # callable -> installed RAM GB (None = hostinfo); <16 GB caps the pool at 2


def idle_state(playing, vrchat_running, in_hub):
    """the idle rule (unit-tested): idle = no play heartbeat AND (VRChat is not running OR the player is in the hub)"""
    return (not playing) and ((not vrchat_running) or bool(in_hub))


class ProcessProbe:
    """is VRChat running? cached (a process list costs ~100 ms); an unreadable answer counts as 'running' (the conservative one)"""

    def __init__(self, ttl=10.0, clock=time.monotonic, runner=None):
        self.ttl, self.clock, self.runner = ttl, clock, runner or self._run
        self.at, self.val = -1e9, True

    @staticmethod
    def _run():
        if sys.platform == "win32":
            r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq VRChat.exe", "/NH"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=10, stdin=subprocess.DEVNULL, creationflags=0x08000000)       # German tasklist prints cp850 umlauts (0x81)
            return "vrchat.exe" in (r.stdout or "").lower()
        r = subprocess.run(["pgrep", "-f", "VRChat"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, stdin=subprocess.DEVNULL)
        return r.returncode == 0

    def running(self):
        now = self.clock()
        if now - self.at >= self.ttl:
            try:
                self.val = bool(self.runner())
            except Exception:                               # noqa: BLE001
                self.val = True
            self.at = now
        return self.val


CAP_LOG_STEP = 2                  # a worker limit change is logged at once only when it moved by this much since the last logged value
CAP_LOG_EVERY_S = 600.0            # ... a smaller change at most this often


# ---- worker limit (comp-parallel) ----------------------------------------------------------------------------------------
def worker_count(cpu_count, free_ram_gb, vrchat_running, max_workers=MAX_WORKERS):
    """min(cpu_count - CPU_RESERVE, free_RAM_GB / RAM_PER_WORKER_GB, max_workers), at least 1. 1 while VRChat runs or a
    reading is unknown / low: the conservative answer, exactly the old single-converter behaviour."""
    if vrchat_running:
        return 1
    try:
        cpu = int(cpu_count)
        free = float(free_ram_gb)
    except (TypeError, ValueError):
        return 1
    if cpu < 1 or not math.isfinite(free) or free <= 0:
        return 1
    return max(1, min(cpu - CPU_RESERVE, int(free / RAM_PER_WORKER_GB), int(max_workers)))


def cpu_count():
    try:
        return int(os.cpu_count() or 1)
    except Exception:                                       # noqa: BLE001
        return None


def free_ram_gb():
    """free / available RAM in GB from the companion's OS readers (hostinfo; -1 / a failing read = unknown -> None)"""
    try:
        import hostinfo
        mb = hostinfo.HOST.public().get("ram_free_mb")
        mb = float(mb)
        return mb / 1024.0 if mb >= 0 else None
    except Exception:                                       # noqa: BLE001
        return None


def total_ram_gb():
    """installed RAM in GB (hostinfo; -1 / a failing read = unknown -> None)"""
    try:
        import hostinfo
        mb = hostinfo.HOST.public().get("ram_total_mb")
        mb = float(mb)
        return mb / 1024.0 if mb >= 0 else None
    except Exception:                                       # noqa: BLE001
        return None


def background_worker_limit(worker_limit, total_ram=None, playing=False, vr_world=False):
    """Size of the shared background pool: min(worker limit, BG_WORKERS_MAX = 4).

    One while a VR world runs / the play= heartbeat is valid (a live request always has absolute priority), and at
    most two on a machine under BG_SMALL_RAM_GB installed RAM. A missing / broken reading stays at the worker limit
    (the scheduler's own conservative rule already answered 1 there)."""
    if playing or vr_world:
        return 1
    try:
        n = max(1, min(int(worker_limit), BG_WORKERS_MAX))
    except (TypeError, ValueError):
        return 1
    if total_ram is not None:
        try:
            if float(total_ram) < BG_SMALL_RAM_GB:
                n = min(n, 2)
        except (TypeError, ValueError):
            pass
    return n


class WorkerRule:
    """The worker limit of the scheduler, cached for `ttl` seconds (30 s by default): cpu_count, free RAM and whether VRChat runs
    are re-read on every refresh, never on every dispatch. Tests supply a fake clock + fake readings/process table."""

    def __init__(self, clock=time.monotonic, ttl=WORKER_TTL_S, cpu=None, free=None, vrchat=None, max_workers=MAX_WORKERS, speed=None):
        self.speed = speed
        self.clock, self.ttl, self.max_workers = clock, ttl, max_workers
        self._cpu = cpu or cpu_count
        self._free = free or free_ram_gb
        self._vrchat = vrchat or ProcessProbe(ttl=ttl).running
        self.at, self.value = None, 1

    @staticmethod
    def _read(fn, default):
        try:
            return fn()
        except Exception:                                   # noqa: BLE001 - a failing probe = the conservative answer
            return default

    def refresh(self):
        level = None
        if self.speed is not None:
            try:
                level = self.speed()
            except Exception:                               # noqa: BLE001 - a broken settings read = the conservative answer
                level = None
        if convert_speed.is_level(level):
            self.value = convert_speed.workers(level, self._read(self._cpu, None),
                                               self._read(self._free, None), total_ram_gb())
        else:
            # DEFAULT / unset: beta.19 policy, including 1 while VRChat (or another game) runs.
            self.value = worker_count(self._read(self._cpu, None), self._read(self._free, None),
                                      bool(self._read(self._vrchat, True)), self.max_workers)
        self.at = self.clock()
        return self.value

    def __call__(self):
        now = self.clock()
        if self.at is None or now - self.at >= self.ttl:
            return self.refresh()
        return self.value


# ---- one converter run ---------------------------------------------------------------------------------------------------
class Work:
    def __init__(self, wid, game, kind, seq, pct_fn=None, cancel_check=None, world=None):
        self.id, self.game, self.kind, self.seq = wid, game, kind, seq
        self.pct_fn, self.cancel_check = pct_fn, cancel_check
        self.world = world              # world key this job belongs to (None = no world / a hub prewarm)
        self.state = WAITING
        self.proc = None
        self.coop = None                # threading.Event for an IN-PROCESS job (attach_inproc): cleared while paused
        self.t_start = None
        self.paused_at = None           # clock() of the running pause
        self.paused_total = 0.0
        self._delta_mark = 0.0          # paused seconds already handed to take_paused_delta
        self.paused_pct = None
        self.by = None                  # id of the job this one was paused for

    def pct(self):
        try:
            p = self.pct_fn() if self.pct_fn else None
        except Exception:                                   # noqa: BLE001
            p = None
        return None if p is None else int(max(0, min(99, p)))

    def pct_text(self):
        p = self.pct()
        return "?" if p is None else "%d%%" % p


class Scheduler:
    def __init__(self, log=print, clock=time.monotonic, pauser=None):
        self.log_fn, self.clock = log, clock
        self.pauser = pauser or ProcPauser()
        self.cv = threading.Condition()
        self.works = []
        self.env = None
        self.enabled = False
        self.world = None               # current VRChat world key (set_world on a world change)
        self.world_seq = 0
        self.seq = 0
        self.last_p3_end = -1e9
        self.decisions = []
        self._tls = threading.local()
        self._waitlogged = set()
        self._cap_last = None
        self._cap_logged, self._cap_logged_at = None, None     # last LOGGED worker limit + its clock (see _cap_log_due)
        self.requests = {}
        self.externals = {}             # game -> converters an own-process builder (gtavc) runs outside the pool: shown in status, never admitted here

    def request(self, kind, spec, req):
        """Record receipt, before a worker can block on background work."""
        if not self.enabled:
            return
        with self.cv:
            self.requests.setdefault((kind, spec, req), {"at": self.clock(), "started": False, "warning": None})

    def note_external_start(self, kind, spec_prefix):
        """a live request is being served by an in-process / own-process builder that never takes a converter slot (gtavc): mark it started (no 10 s
        'waiting for a converter slot' warning, no 'live request queued' hold of other games' background builds that never ends)"""
        if not self.enabled:
            return
        with self.cv:
            for (k, spec, _req), record in self.requests.items():
                if k == kind and spec.startswith(spec_prefix):
                    record["started"] = True
                    record["warning"] = None
            self.cv.notify_all()

    def request_done(self, kind, spec, req):
        with self.cv:
            self.requests.pop((kind, spec, req), None)
            self.cv.notify_all()

    def _started(self, w):
        if w.kind != LIVE:
            return
        self._log("%s starts (live)" % self._name(w))
        identity = getattr(w, "request", None)
        for (kind, spec, req), record in self.requests.items():
            if (kind, spec, req) == identity:
                record["started"] = True
                record["warning"] = None

    def _watchdog(self):
        for (kind, spec, req), record in self.requests.items():
            if not record["started"] and record["warning"] is None and self.clock() - record["at"] >= LIVE_START_TIMEOUT_S:
                record["warning"] = "LIVE %s %s req=%s has not started within 10 s; waiting for a converter slot" % (kind, spec, req)
                self._log(record["warning"])

    def _background_hold(self, game):
        with self.cv:
            if any(not r["started"] for r in self.requests.values()):
                return "live request queued"
        current = self.env.game_now()
        # Unity worlds may identify the whole engine; concrete jobs use unity.<game>.
        if self._world_now() is not None and current is not None and (game == current or game.startswith(current + ".")):
            return "world active"
        return None

    # -- configuration
    def configure(self, env, log=None):
        with self.cv:
            self.env = env
            self.enabled = env is not None
            if log is not None:
                self.log_fn = log
            self.cv.notify_all()

    def speed_changed(self):
        """Resize admission immediately; already running work drains without cancellation."""
        with self.cv:
            if self.env is not None and self.env.speed is not None:
                for w in self.works:
                    if w.proc is not None and w.state != DONE:
                        convert_speed.set_priority(w.proc, self.env.speed())
            self.poke()

    def poke(self):
        """the player state changed (play=, world): re-evaluate now"""
        if not self.enabled:
            return
        cur = self._world_now()
        if cur != self.world:                               # a test / caller updated Env.world without set_world(): do the world change now
            self.set_world(cur)
            return
        with self.cv:
            self._dispatch()
            self.cv.notify_all()

    def _world_now(self):
        """current world key: the Env's callable when it has one, else the value set with set_world() (test / old env)"""
        if self.env is not None and getattr(self.env, "world", None) is not None:
            try:
                return self.env.world()
            except Exception:                               # noqa: BLE001 - a broken world probe must not stop the scheduler
                return self.world
        return self.world

    def set_world(self, world):
        """The VRChat world changed (companion.handle: 'world'). Jobs of the PREVIOUS world are demoted to background and paused, so
        the current world's live request gets the converter slot; they resume (nothing lost) once it is free. -> number demoted.
        A None world (left an allowed world) pauses nothing."""
        if not self.enabled:
            self.world = world
            return 0
        with self.cv:
            self.world_seq += 1
            if world == self.world:
                self.world = world
                return 0
            old, self.world = self.world, world
            n = 0
            if world is not None:
                now = self.clock()
                for w in list(self.works):
                    if w.world is None or w.world == world or self.prio(w) > P2:
                        continue
                    was = KIND_NAMES.get(w.kind, w.kind)
                    w.kind, n = BG, n + 1
                    stopped = w.state == RUNNING and self._pause(w, "world:" + str(world), now)
                    self._log("%s (%s, world %s) demoted to background for world %s%s" % (
                        self._name(w), was, w.world, world, " (paused %s)" % w.pct_text() if stopped else ""))
            self._dispatch()
            self.cv.notify_all()
            return n

    def attach_inproc(self, w, pauser=None):
        """An in-process converter (no child process: unitygame.CompanionBuilder) becomes pausable: the job gets a cooperative
        event and the converter calls checkpoint(w) at progress stages. `pauser` (optional) is an extra callback(True=pause /
        False=resume); a raising callback does not break the scheduler."""
        if w is None:
            return
        with self.cv:
            w.coop = threading.Event()
            if w.state != PAUSED:
                w.coop.set()
            self._started(w)
            if pauser is not None:
                w.coop_pauser = pauser
            self._dispatch()
            self.cv.notify_all()

    def checkpoint(self, w):
        """In-process converter: block here while the scheduler paused this job (world change / a live job preempts it). Returns
        at once for a running job, a disabled scheduler or a job that already ended. Nothing is lost: the converter continues
        exactly where it stopped."""
        if w is None:
            return
        with self.cv:
            while w.state == PAUSED and w in self.works:
                self.cv.wait(POLL_S)

    def tick_loop(self, stop, every=1.0):
        while not stop.wait(every):
            self.poke()

    # -- labels (thread local, like buildprog.cancel_scope)
    @contextlib.contextmanager
    def scope(self, kind, game=None, request=None):
        previous_request = getattr(self._tls, "request", None)
        self._tls.request = request
        prev = getattr(self._tls, "label", None)
        self._tls.label = (kind, game)
        try:
            yield
        finally:
            self._tls.label = prev
            self._tls.request = previous_request

    def label(self):
        return getattr(self._tls, "label", None) or (LIVE, None)

    # -- priorities
    def prio(self, w):
        if w.kind == LIVE:
            return P1
        if w.kind == HINT:
            return P2
        gn = self.env.game_now() if self.env else None
        return P3 if (gn is not None and w.game == gn) else P4

    def _eligible(self, w, now, start):
        """may w run now? (start: a first start / resume; a running P3 is not re-throttled)"""
        p = self.prio(w)
        env = self.env
        if p <= P2:
            return True
        if start and self._background_hold(w.game):
            return False
        if env.playing():
            return False
        if p == P3:
            if start and not env.idle() and now - self.last_p3_end < P3_GAP_S:
                return False
            return True
        if env.game_now() == "gtavc":                                           # the GTA VC world is current: other games' pre-converts stay paused (its tiles need the slot)
            return False
        return bool(env.idle()) and bool(env.owned(w.game))                      # P4

    def cap(self):
        """current admission limit of the shared pool: 1 while a VR world runs / playing / not idle; otherwise the
        background pool size = min(scheduler worker limit, 4), 2 on a machine under 16 GB RAM."""
        env = self.env
        if env is not None and not env.playing() and getattr(env, "loading", lambda: False)():
            return max(CAP_PLAYING, min(8, (os.cpu_count() or 4) - 2))     # the current world is loading (universal '[GSVR-LOAD]' convention): converters may use the PC
        if env is None or env.playing() or not env.idle():
            return CAP_PLAYING
        if env.workers is None:
            return CAP_PLAYING
        try:
            workers = env.workers()
        except Exception:                                   # noqa: BLE001 - a broken probe = the conservative single worker
            return CAP_PLAYING
        ram = None
        if getattr(env, "ram_total", None) is not None:
            try:
                ram = env.ram_total()
            except Exception:                               # noqa: BLE001
                ram = None
        if ram is None:
            ram = total_ram_gb()
        level = None
        if env.speed is not None:
            try:
                level = env.speed()
            except Exception:                               # noqa: BLE001 - a broken settings read = the conservative single worker
                level = None
        if convert_speed.is_level(level):
            return max(1, int(workers))
        return background_worker_limit(workers, ram)

    def background_headroom(self):
        """free slots of the shared background pool right now: cap minus every admitted job (running / a waiting job that
        may start now). The pre-convert worker and the NFS garage / track / tile managers all start through begin(), so
        they share this one number. None when the scheduler is disabled (the caller then uses its own worker count)."""
        if not self.enabled or self.env is None:
            return None
        with self.cv:
            if self.env.playing():
                return 0
            now = self.clock()
            used = 0
            for w in self.works:
                if w.state == RUNNING:
                    used += 1
                elif w.state == WAITING and self._eligible(w, now, True):
                    used += 1                      # it will take the next slot before a new job
            return max(0, self.cap() - used)

    def _key(self, w):
        p = self.prio(w)
        return (p, self.env.rank(w.game) if p == P4 else 0, w.seq)

    # -- decisions
    def _log(self, text):
        line = "sched: " + text
        self.decisions.append(line)
        del self.decisions[:-LOG_KEEP]
        try:
            self.log_fn(line)
        except Exception:                                   # noqa: BLE001
            pass

    def _name(self, w):
        return "P%d %s" % (self.prio(w), w.id)

    def _pause(self, w, by, now):
        """pause a spawned running work (child process) or an in-process job (cooperative event); False when it cannot be paused"""
        if w.proc is not None:
            if not self.pauser.pause(w.proc):
                return False
        elif w.coop is not None:
            w.coop.clear()
            fn = getattr(w, "coop_pauser", None)
            if fn is not None:
                try:
                    fn(True)
                except Exception:                           # noqa: BLE001 - a cosmetic callback never blocks the pause
                    pass
        else:
            return False
        w.paused_pct = w.pct()
        w.state, w.paused_at, w.by = PAUSED, now, by
        return True

    def _resume(self, w, now):
        if w.proc is not None:
            self.pauser.resume(w.proc)
        elif w.coop is not None:
            w.coop.set()
            fn = getattr(w, "coop_pauser", None)
            if fn is not None:
                try:
                    fn(False)
                except Exception:                           # noqa: BLE001
                    pass
        if w.paused_at is not None:
            w.paused_total += now - w.paused_at
        w.paused_at = None
        w.state = RUNNING

    def _cap_log_due(self, cap, now):
        """log a worker limit change only when it moved by CAP_LOG_STEP or more since the last LOGGED value, or (smaller moves) at most once per
        CAP_LOG_EVERY_S - the limit itself is untouched (11 <-> 12 flapping every 30-60 s no longer fills the log)"""
        if self._cap_logged is None or abs(cap - self._cap_logged) >= CAP_LOG_STEP:
            return True
        if cap == self._cap_logged:
            return False                                        # flapped back to the logged value: nothing new to say
        return now - self._cap_logged_at >= CAP_LOG_EVERY_S

    def _dispatch(self):
        """caller holds cv. Idempotent: pauses what must not run, admits / resumes what may, preempts worse jobs."""
        if not self.enabled or self.env is None:
            return
        now = self.clock()
        self._watchdog()
        active = lambda: [x for x in self.works if x.state == RUNNING]            # noqa: E731
        # 1. running background work that is not allowed now (play=1, left idle, game no longer owned) -> pause
        for w in list(active()):
            if (w.proc is not None or w.coop is not None) and not self._eligible(w, now, False):
                why = "play=1" if self.env.playing() else "not idle"
                if self._pause(w, None, now):
                    self._log("%s (paused %s: %s)" % (self._name(w), w.pct_text(), why))
        # 2. over the cap because a P1 started its converter: pause the worst spawned jobs that are worse than the best one.
        #    A worker limit that FELL (VRChat started / RAM got low) never pauses a running job here: those finish, and step 3
        #    starts nothing above the new limit.
        cap = self.cap()
        if cap != self._cap_last:
            if self._cap_log_due(cap, now):
                self._log("worker limit %d%s" % (cap, "" if self._cap_logged is None else " (was %d)" % self._cap_logged))
                self._cap_logged, self._cap_logged_at = cap, now
            self._cap_last = cap
        if any((x.proc is not None or x.coop is not None) and self.prio(x) == P1 for x in active()):
            while True:
                act = [x for x in active() if x.proc is not None or x.coop is not None]   # only jobs whose converter RUNS count: a cache hit never starts one
                if len(act) <= cap:
                    break
                best = min(self.prio(x) for x in act)
                vic = [x for x in act if self.prio(x) > best]
                if not vic:
                    break
                v = max(vic, key=lambda x: (self.prio(x), x.seq))
                by = min(act, key=lambda x: self._key(x))
                if not self._pause(v, by.id, now):
                    v.proc = None                               # cannot be paused: leave it running, do not retry forever
                    v.coop = None
                    continue
                self._log("%s (%s) preempts %s (paused %s)" % (self._name(by), KIND_NAMES.get(by.kind, by.kind), self._name(v), v.pct_text()))
        # 3. admit waiting / resume paused work in order while there is room (or a worse job to pause)
        cands = sorted([x for x in self.works if x.state in (WAITING, PAUSED)], key=self._key)
        for c in cands:
            if not self._eligible(c, now, True):
                if c.state == WAITING and (c.id, "wait") not in self._waitlogged:
                    self._waitlogged.add((c.id, "wait"))
                    self._log("%s waits (%s)" % (self._name(c), "play=1" if self.env.playing() else
                                                 "idle only" if self.prio(c) == P4 else "throttled"))
                continue
            act = active()
            if len(act) >= self.cap():
                if any(x.proc is None and x.coop is None and self.prio(x) == P1 for x in act):
                    continue                                    # a live job is about to start its converter: step 2 decides at attach()
                vic = [x for x in act if (x.proc is not None or x.coop is not None) and self.prio(x) > self.prio(c)]
                if not vic:
                    continue
                v = max(vic, key=lambda x: (self.prio(x), x.seq))
                if not self._pause(v, c.id, now):
                    v.proc = None
                    v.coop = None
                    continue
                self._log("%s (%s) preempts %s (paused %s)" % (self._name(c), KIND_NAMES.get(c.kind, c.kind), self._name(v), v.pct_text()))
            if c.state == PAUSED:
                self._resume(c, now)
                self._log("%s resumed (was paused %s)" % (self._name(c), c.paused_pct if c.paused_pct is None else "%d%%" % c.paused_pct))
            else:
                c.state, c.t_start = RUNNING, now
                self._waitlogged.discard((c.id, "wait"))
                if self.prio(c) > P1:
                    self._log("%s starts (%s)" % (self._name(c), KIND_NAMES.get(c.kind, c.kind)))
        self.cv.notify_all()

    # -- the three hooks buildprog.run / rosebuild call
    def begin(self, wid, game=None, kind=None, pct_fn=None, cancel_check=None, world=None):
        """block until the converter may start -> Work, or None when cancel_check() became true while waiting. P1 is admitted at once.
        A newer LIVE request pauses an older live job (it is stale now; it resumes afterwards), so a live request never waits
        behind one from a previous world (companion.handle set_world demotes those to background first)."""
        if not self.enabled:
            return None
        lk, lg = self.label()
        kind = kind or lk
        with self.cv:
            self.seq += 1
            w = Work(wid, game or lg or game_id(wid), kind, self.seq, pct_fn, cancel_check,
                     world if world is not None else self._world_now())
            w.request = getattr(self._tls, "request", None)
            self.works.append(w)
            if kind == LIVE:
                w.state, w.t_start = RUNNING, self.clock()
                for old in [x for x in self.works if x is not w and x.id != w.id and x.state == RUNNING and self.prio(x) == P1]:
                    if self._pause(old, w.id, self.clock()):
                        self._log("%s (live) supersedes %s (paused %s)" % (self._name(w), self._name(old), old.pct_text()))
            self._dispatch()
            while w.state == WAITING:
                if cancel_check is not None and cancel_check():
                    self.works.remove(w)
                    self._waitlogged.discard((w.id, "wait"))
                    self._dispatch()
                    return None
                self.cv.wait(POLL_S)
                self._dispatch()
            return w

    def attach(self, w, proc):
        """the converter process exists now: from here on it can be paused. Only now a P1 job preempts (a cache hit never gets here)."""
        if w is None:
            return
        with self.cv:
            w.proc = proc
            self._started(w)
            if self.env is not None and self.env.speed is not None:
                convert_speed.set_priority(proc, self.env.speed())
            self._dispatch()

    def finish(self, w):
        if w is None:
            return
        with self.cv:
            if w in self.works:
                self.works.remove(w)
            if w.coop is not None:
                w.coop.set()                                # release a thread waiting in checkpoint()
            if w.paused_at is not None:
                w.paused_total += self.clock() - w.paused_at
                w.paused_at = None
            w.state = DONE
            if self.prio(w) == P3:
                self.last_p3_end = self.clock()
            self._waitlogged.discard((w.id, "wait"))
            self._dispatch()

    def take_paused_delta(self, w):
        """seconds this work spent paused since the last call (buildprog.run moves its timeout by it)"""
        if w is None:
            return 0.0
        with self.cv:
            total = w.paused_total + (self.clock() - w.paused_at if w.paused_at is not None else 0.0)
            d, w._delta_mark = total - w._delta_mark, total
            return max(0.0, d)

    def is_paused(self, w):
        return w is not None and w.state == PAUSED

    # -- a live request for work that is already queued / running as background: it becomes that priority
    def boost(self, match, kind=LIVE, request=None):
        """the world asks for exactly the pack a background job builds (wait_same): that job takes the priority of the request. -> count"""
        n = 0
        request = request or getattr(self._tls, "request", None)
        with self.cv:
            for w in self.works:
                if w.id == match or w.id.startswith(match + "."):
                    if request is not None:
                        w.request = request
                    if (kind == LIVE and w.kind != LIVE) or (kind == HINT and w.kind == BG):
                        w.kind = kind
                        n += 1
                    if request is not None and (w.proc is not None or w.coop is not None):
                        self._started(w)
            if n:
                self._log("P%d %s boosted (%s request for the pack it builds)" % (P1 if kind == LIVE else P2, match, KIND_NAMES[kind]))
                self._dispatch()
        return n

    # -- non-blocking questions of the producers (a prebuilder that must not block its thread in begin())
    def hold_reason(self, game, kind=BG):
        """why a BACKGROUND job of `game` may not start now: "play" (play=1 heartbeat), "idle" (another game's packs wait for an idle PC: VRChat
        running outside the hub), "unowned", else None. Disabled scheduler: None (the caller's own rules apply)."""
        if not self.enabled or self.env is None:
            return None
        env = self.env
        if env.playing():
            return "play"
        if kind in (LIVE, HINT):
            return None
        reason = self._background_hold(game)
        if reason:
            return reason
        gn = env.game_now()
        if gn is not None and game != gn and getattr(env, "loading", lambda: False)():
            return "loading"                                     # universal: while the current world loads, other games' background builds wait
        if gn == "gtavc" and game != "gtavc":
            return "world"                                       # the GTA VC world is current: other games' background builds (also the NFSU2 managers) wait
        if gn is not None and game == gn:
            return None                                          # P3: the game being played
        if not env.owned(game):
            return "unowned"
        return None if env.idle() else "idle"                    # P4

    def admissible(self, game, kind=BG):
        """a background job of `game` would be admitted at once (not held, a converter slot is free): the shared worker threads (models, map)
        start their background work only then, so they never sit in begin() while a live request waits behind them"""
        if not self.enabled:
            return True
        if self.hold_reason(game, kind) is not None:
            return False
        with self.cv:
            return len([w for w in self.works if w.state == RUNNING]) < self.cap()

    # -- status
    EXTERNAL_TTL_S = 30.0

    def set_external(self, game, running, queued=0, done=0, total=0):
        """an own-process builder (gtavc) reports its converter processes so status.json tells the truth about what runs; a report older than
        EXTERNAL_TTL_S (a builder that died without clearing) disappears by itself. running = 0 clears the row."""
        with self.cv:
            if running or queued:
                self.externals[game] = {"running": int(running), "queued": int(queued), "done": int(done), "total": int(total), "t": self.clock()}
            else:
                self.externals.pop(game, None)

    def summary(self):
        """what converts RIGHT NOW (status.json sched.by_game / running_n / external): jobs of the pool by game + the external builders.
        running = a converter process is alive and not paused; starting = admitted, the converter has not started (cache check)."""
        with self.cv:
            by = {}
            for w in self.works:
                row = by.setdefault(w.game or "?", {"running": 0, "starting": 0, "paused": 0, "waiting": 0})
                if w.state == RUNNING:
                    row["running" if (w.proc is not None or w.coop is not None) else "starting"] += 1
                elif w.state == PAUSED:
                    row["paused"] += 1
                elif w.state == WAITING:
                    row["waiting"] += 1
            now = self.clock()
            for g in [g for g, e in self.externals.items() if now - e["t"] > self.EXTERNAL_TTL_S]:
                del self.externals[g]
            ext = {g: {k: v for k, v in e.items() if k != "t"} for g, e in self.externals.items()}
            for g, e in ext.items():
                row = by.setdefault(g, {"running": 0, "starting": 0, "paused": 0, "waiting": 0})
                row["running"] += e["running"]
                row["waiting"] += e["queued"]
            tot = lambda k: sum(r[k] for r in by.values())                  # noqa: E731
            return {"by_game": by, "external": ext, "running_n": tot("running"), "waiting_n": tot("waiting"), "paused_n": tot("paused")}

    def status(self):
        with self.cv:
            env = self.env
            rows = lambda st: [{"id": w.id, "prio": self.prio(w), "pct": w.pct()} for w in sorted(self.works, key=self._key) if w.state == st]   # noqa: E731
            if not self.enabled or env is None:
                return {"enabled": False}
            cap = self.cap()
            out = {"enabled": True, "mode": "idle" if env.idle() else ("playing" if env.playing() else "busy"), "cap": cap,
                   "conversion_speed": env.speed() if env.speed else convert_speed.DEFAULT,
                   "workers": cap, "world": self.world, "running": rows(RUNNING), "paused": rows(PAUSED), "waiting": rows(WAITING),
                   "last": list(self.decisions[-LOG_KEEP:]),
                   "warnings": [r["warning"] for r in self.requests.values() if r["warning"]]}
            out.update(self.summary())
            hold = {}
            for g, r in out["by_game"].items():                              # why a game's queue does not run (idle / world / play / loading ...)
                if r["waiting"] and not r["running"]:
                    try:
                        why = self.hold_reason(g)
                    except Exception:                                       # noqa: BLE001 - cosmetic
                        why = None
                    if why:
                        hold[g] = why
            out["hold"] = hold
            return out


SCHED = Scheduler()
