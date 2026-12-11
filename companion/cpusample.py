"""Stack sampler for the companion process (comp-perf, 2026-12-10): where do its threads spend CPU?

GSVR_CPU_SAMPLE_S=<seconds> (env) starts one daemon thread that looks at every thread's stack 20x per second for that long, drops the samples that
sit in a blocking wait (lock / sleep / select / accept / socket recv / join) and logs the 12 busiest (function, file:line) pairs and the busiest
thread names. No profiler hooks, ~1 % overhead, off by default. Stdlib only."""
import collections, linecache, os, sys, threading, time

WAIT_FUNCS = {"wait", "sleep", "select", "accept", "recv", "recv_into", "readinto", "read", "join", "acquire", "get", "_wait", "poll", "communicate",
              "serve_forever", "handle_request", "_worker", "waitforsingleobject", "_wait_for_tstate_lock"}


BLOCKING_CALLS = ("sleep(", ".wait(", ".acquire(", ".join(", "select(", ".accept(", ".recv(", ".read(", ".readline(", ".get(timeout", "communicate(", "poll(")


def _busy(frame):
    """False when the leaf frame is parked in a blocking call: by function name, or by the source line it stands on (a C-level time.sleep / Event.wait
    leaves the calling Python frame as the leaf, so its line text is what tells waiting from computing)"""
    name = frame.f_code.co_name.lower()
    if name in WAIT_FUNCS:
        return False
    try:
        line = linecache.getline(frame.f_code.co_filename, frame.f_lineno)
    except Exception:                                              # noqa: BLE001
        return True
    return not any(b in line for b in BLOCKING_CALLS)


def sample(seconds, log, every=0.05):
    me = threading.get_ident()
    names = {}
    top = collections.Counter()
    thr = collections.Counter()
    n = 0
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for t in threading.enumerate():
            names[t.ident] = t.name
        for tid, fr in sys._current_frames().items():
            if tid == me or not _busy(fr):
                continue
            n += 1
            thr[names.get(tid, str(tid))] += 1
            depth, f = 0, fr
            while f is not None and depth < 3:                         # leaf + two callers: enough to see WHO asks for the expensive thing
                top["%s %s:%d" % (f.f_code.co_name, os.path.basename(f.f_code.co_filename), f.f_lineno)] += 1
                f, depth = f.f_back, depth + 1
        time.sleep(every)
    log("cpusample: %d busy samples in %.0f s (20 per s, all threads)" % (n, seconds))
    for k, v in thr.most_common(6):
        log("cpusample: thread %-28s %5d" % (k[:28], v))
    for k, v in top.most_common(14):
        log("cpusample: frame  %-60s %5d" % (k[:60], v))


def start_from_env(log):
    try:
        s = float(os.environ.get("GSVR_CPU_SAMPLE_S") or 0)
    except ValueError:
        return False
    if s <= 0:
        return False
    threading.Thread(target=sample, args=(min(s, 600.0), log), name="cpusample", daemon=True).start()
    return True
