"""Build progress of the converter subprocesses -> status.json "build" (and the GUI progress bars).

Converters (tools/bprog.py) print machine-readable lines on stdout:
    @plan <stage>=<weight> ...            optional: the stages of the run and their rough share of the time
    @progress <stage> <done> <total>      stage <stage> is <done>/<total> finished
Every other line is ordinary log output. A running build is a Job in the process-wide TRACKER; run() starts the subprocess
with its stdout streamed line by line into Job.feed. Jobs exist only while a converter runs (a cache hit never creates one).

status.json "build": [{"kind": "map"|"models"|"hologram"|"war3", "mod": "cstrike", "name": "de_dust2", "pct": 0-100,
                       "eta_s": seconds left (-1 = unknown), "state": "building"}, ...]   (empty list = idle; at most MAX_JOBS)
pct comes from the stage weights; a converter without progress lines gets a time based estimate from the previous build of the
same key (kind|mod|name, kept in <cache-dir>/build_times.json); eta from the rate so far, or from that previous duration.
"""
import contextlib, json, os, signal, subprocess, threading, time

import buildsched, runtime

MAX_JOBS = 24                  # rows of status.json "build" (was 4: with 12 workers the GUI / progress model saw at most 4 of them)
DEFAULT_WEIGHT = 10
KINDS = ("map", "models", "hologram", "war3")


class NotApplicable(Exception):
    """Converter exit 3: skip permanently for this input/converter version."""


class Job:
    def __init__(self, tracker, kind, mod, name, hist_s=None):
        self.tracker, self.kind, self.mod, self.name = tracker, kind, mod, name
        self.t0 = time.monotonic()
        self.hist_s = hist_s
        self.plan = {}                 # stage -> weight
        self.stages = {}               # stage -> (done, total)
        self.order = []
        self.current = ""              # stage of the last @progress line (status.json "build"[].stage)
        self.best = 0.0                # pct never goes down
        self.work = None               # buildsched.Work once the run asked the scheduler for a slot (state waiting / running / paused)

    def feed(self, line):
        """One stdout line of the converter -> True when it was a progress line (@plan / @progress)."""
        if not line.startswith("@"):
            return False
        parts = line.split()
        try:
            if parts[0] == "@plan":
                plan = {}
                for item in parts[1:]:
                    k, _, v = item.partition("=")
                    if k and v:
                        plan[k[:24]] = max(1, min(int(v), 1000))
                if plan:
                    self.plan = plan
                return True
            if parts[0] == "@progress" and len(parts) >= 4:
                stage, done, total = parts[1][:24], int(parts[2]), int(parts[3])
                if total <= 0:
                    return True
                if stage not in self.stages:
                    self.order.append(stage)
                self.stages[stage] = (max(0, min(done, total)), total)
                self.current = stage
                return True
        except ValueError:
            return True
        return False

    def _pct_stages(self):
        if not self.stages:
            return None
        names = list(self.plan) + [s for s in self.order if s not in self.plan]
        tot = sum(self.plan.get(s, DEFAULT_WEIGHT) for s in names)
        got = 0.0
        for s in names:
            if s in self.stages:
                d, t = self.stages[s]
                got += self.plan.get(s, DEFAULT_WEIGHT) * d / t
        return 100.0 * got / tot if tot else None

    def elapsed(self, now=None):
        """seconds the converter really ran: without the time the job waited for a slot and without the time it was paused for a better job
        (build_times.json used to store 6000 s for a 11 s UT2004 map that sat paused for hours: every ETA derived from it was nonsense)"""
        now = time.monotonic() if now is None else now
        w = self.work
        ts = getattr(w, "t_start", None) if w is not None else None
        if ts is None:
            return now - self.t0
        paused = getattr(w, "paused_total", 0.0) + ((now - w.paused_at) if getattr(w, "paused_at", None) is not None else 0.0)
        return max(0.0, now - ts - paused)

    def snapshot(self, now=None):
        el = self.elapsed(now)
        pct = self._pct_stages()
        eta = -1.0
        hist_eta = max(0.0, self.hist_s - el) if self.hist_s else None
        if pct is None:
            if self.hist_s:                                   # no progress lines: time based guess, never 100 before the end
                pct = min(95.0, 100.0 * el / self.hist_s)
                eta = hist_eta
            else:
                pct = 0.0
        elif pct >= 100.0:
            eta = 0.0
        elif pct >= 8.0 and el >= 2.0:
            eta = el * (100.0 - pct) / pct                    # rate so far
        elif hist_eta is not None:
            eta = hist_eta
        pct = max(self.best, min(pct, 99.0))                 # 100 is never shown: the job disappears when the converter exits
        self.best = pct
        state = "building"
        w = self.work
        if w is not None:                                    # the scheduler holds this job (waiting for a slot / paused for a better one): NOT converting
            st = getattr(w, "state", None)
            if st == buildsched.WAITING:
                state, eta = "waiting", -1.0
            elif st == buildsched.PAUSED:
                state, eta = "paused", -1.0
        return {"kind": self.kind, "mod": self.mod, "name": self.name, "pct": int(pct),
                "eta_s": int(round(eta)) if eta >= 0 else -1, "state": state, "stage": self.current}

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        self.tracker.finish(self, ok=et is None)
        return False


class Tracker:
    def __init__(self):
        self.lock = threading.Lock()
        self.jobs = []
        self.history = {}
        self.path = None

    def set_history_file(self, path):
        with self.lock:
            self.path = path
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    d = json.load(fh)
                self.history = {str(k): float(v) for k, v in d.items() if isinstance(v, (int, float)) and v > 0}
            except (OSError, ValueError, AttributeError):
                self.history = {}

    @staticmethod
    def hkey(kind, mod, name):
        return f"{kind}|{mod}|{name}"

    def job(self, kind, mod, name):
        """Context manager: with TRACKER.job("map", "cstrike", "de_dust2") as j: run(argv, on_line=j.feed)"""
        name = (name or "").split("@")[0][:48]
        j = Job(self, kind, mod or "", name, self.history.get(self.hkey(kind, mod or "", name)))
        with self.lock:
            self.jobs.append(j)
        return j

    def finish(self, job, ok=True):
        path, data = None, None
        with self.lock:
            if job in self.jobs:
                self.jobs.remove(job)
            if ok:
                self.history[self.hkey(job.kind, job.mod, job.name)] = max(1.0, job.elapsed())
                if len(self.history) > 200:
                    for k in list(self.history)[:50]:
                        del self.history[k]
                path, data = self.path, dict(self.history)
        if path:
            try:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(data, fh)
                os.replace(tmp, path)
            except OSError:
                pass

    def public(self):
        now = time.monotonic()
        with self.lock:
            return [j.snapshot(now) for j in self.jobs[:MAX_JOBS]]


TRACKER = Tracker()


class Cancelled(Exception):
    """a converter run was aborted on request (CancelToken.cancel): the subprocess is killed, its half-written .tmp output removed"""


class CancelToken:
    """Abort handle of ONE background build (a background pre-build item, warm models request). The thread that runs the build opens
    cancel_scope(token); run() then watches the token and kills the converter when another thread calls cancel().
    pct() = progress of the running converter (0-100, None = unknown), so a nearly finished build is not thrown away."""

    def __init__(self):
        self.event = threading.Event()
        self.job = None

    def cancel(self):
        self.event.set()

    def is_set(self):
        return self.event.is_set()

    def pct(self):
        j = self.job
        try:
            return j._pct_stages() if j is not None else None
        except Exception:                                  # noqa: BLE001 - a progress read never matters
            return None


_tls = threading.local()


@contextlib.contextmanager
def cancel_scope(token):
    """with cancel_scope(tok): every run() of THIS thread is abortable through tok (no change to the builders' signatures)"""
    prev = getattr(_tls, "token", None)
    _tls.token = token
    try:
        yield token
    finally:
        _tls.token = prev


CANCEL_POLL_S = 0.25


def _kill(p, group):
    """kill the converter (and its bake pool when it leads its own process group)"""
    try:
        if group and os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except OSError:
        try:
            p.kill()
        except OSError:
            pass


def run(argv, timeout, on_line=None, **popen_kw):
    """subprocess.run(capture_output, text) replacement that streams stdout lines into on_line while the child runs.
    Progress lines (@plan / @progress, when on_line returns True) are not part of the returned stdout.
    -> CompletedProcess; raises subprocess.TimeoutExpired / OSError like subprocess.run, and Cancelled when the thread's
    cancel_scope token is cancelled (before or during the run).
    comp-scheduler: with the central scheduler enabled (buildsched.SCHED) the run first waits for its admission (P2-P4), is registered with its
    process once started (a better job may pause it: SIGSTOP / NtSuspendProcess, resumed later - nothing is lost) and reports its end.
    The time spent paused does not count against `timeout`."""
    token = getattr(_tls, "token", None)
    if token is not None:
        if token.is_set():
            raise Cancelled()
        j = getattr(on_line, "__self__", None)
        if isinstance(j, Job):
            token.job = j
    S = buildsched.SCHED
    work = None
    if S.enabled:
        j = getattr(on_line, "__self__", None)
        wid = buildsched.job_id(j) if isinstance(j, Job) else os.path.basename(str(argv[-1] if argv else "converter"))
        work = S.begin(wid, game=buildsched.game_id(j.mod) if isinstance(j, Job) else None,
                       pct_fn=(j._pct_stages if isinstance(j, Job) else None),
                       cancel_check=token.is_set if token is not None else None)
        if work is None:
            raise Cancelled()
        if isinstance(j, Job):
            j.work = work
    try:
        return _run_child(argv, timeout, on_line, token, work, popen_kw)
    finally:
        if work is not None:
            S.finish(work)


def _run_child(argv, timeout, on_line, token, work, popen_kw):
    S = buildsched.SCHED
    group = False
    if work is not None and os.name == "posix" and "start_new_session" not in popen_kw:
        popen_kw = dict(popen_kw, start_new_session=True)       # its own process group: pausing / killing reaches the bake pool too
        group = True
    if work is not None and S.env is not None and S.env.speed is not None and S.env.speed() == "max":
        popen_kw = dict(popen_kw)
        if popen_kw.get("preexec_fn") is runtime._nice:
            popen_kw.pop("preexec_fn")
        popen_kw["creationflags"] = popen_kw.get("creationflags", 0) & ~runtime.BELOW_NORMAL_PRIORITY_CLASS
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                         errors="replace", **popen_kw)
    runtime.limit_child_memory(p)                          # Windows: job memory cap (GSVR_CONV_MEM_MB, default 8 GB)
    if work is not None:
        S.attach(work, p)
    out, err = [], []

    def pump_out():
        for line in p.stdout:
            line = line.rstrip("\r\n")
            if on_line is not None and on_line(line):
                continue
            out.append(line)

    ts = [threading.Thread(target=pump_out, daemon=True),
          threading.Thread(target=lambda: err.extend(ln.rstrip("\r\n") for ln in p.stderr), daemon=True)]
    for t in ts:
        t.start()
    cancelled = False
    try:
        if token is None and work is None:
            p.wait(timeout=timeout)
        else:
            end = time.monotonic() + (timeout if timeout else 1e9)
            while True:
                try:
                    p.wait(timeout=CANCEL_POLL_S)
                    break
                except subprocess.TimeoutExpired:
                    if token is not None and token.is_set():
                        cancelled = True
                        _kill(p, group)
                        p.wait()
                        break
                    if work is not None:
                        end += S.take_paused_delta(work)
                    if time.monotonic() >= end:
                        raise
    except subprocess.TimeoutExpired:
        _kill(p, group)
        p.wait()
        raise
    finally:
        for t in ts:
            t.join(5)
        for f in (p.stdout, p.stderr):
            try:
                f.close()
            except OSError:
                pass
    if cancelled:
        for a in argv:                                     # the converter's half-written output (<key>.tmp) goes with it
            if isinstance(a, str) and a.endswith(".tmp"):
                try:
                    os.remove(a)
                except OSError:
                    pass
        raise Cancelled()
    return subprocess.CompletedProcess(argv, p.returncode, "\n".join(out) + ("\n" if out else ""),
                                       "\n".join(err) + ("\n" if err else ""))
