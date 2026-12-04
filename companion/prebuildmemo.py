"""Pre-build failure memory (companion, 2026-12-04). A background pre-build must never spend the same 600 s converter
timeout on a pack that already failed with the current converter version.

Field log (Stefan's PC): the NFSU2 track pre-build retried a4023 / a4083 every cycle (10 min lost per attempt), so the
queue never got to the other tracks. The zfix pass on a4084 / a4104 had the same shape. Root cause is fixed in the
converter / zfix (tools/ug2geom.py, tools/zfix.py), this module is the scheduler-side guard: a failed spec is remembered
in the cache dir per converter version; the same session does not try it again, a converter update (new cache version)
retries it exactly once. One log line per spec, never one per cycle.

`FailureMemo` is deliberately tiny and stdlib only. It is shared by the NFSU2 tile pre-build (nfsu2.TilePrebuild) and
can be used by the track pre-build / any future pre-build: the spec string is the cache-level pack name
(`nfsu2.tile.a17`, `nfsu2.track.a4023`, ...), so one file covers every kind.

File: `<cache_dir>/nfsu2-prebuild-failed.json`
  {"version": "v-<converter version>", "failed": {"nfsu2.track.a4023": {"error": "...", "at": 1764...}}}

Rules:
  * failed() is True only for an entry written by the CURRENT version; a version change starts a clean sheet (the
    "retry once after a converter update"), and a repeated failure is then written under the new version.
  * record() is best effort: an unwritable cache dir / a corrupt file never breaks the pre-build (in-memory only).
  * The write is atomic (tmp + os.replace), so a companion killed mid-write cannot leave half a JSON file.
"""
import json
import os
import threading
import time

FILENAME = "nfsu2-prebuild-failed.json"
MAX_ENTRIES = 512                       # one small file; the oldest entries go first
LOG_MAX = 160                           # error text kept per spec


class FailureMemo:
    """Persisted failed specs of one converter version. Thread-safe (the companion may have a live request and a
    pre-build in different threads); every public method swallows I/O errors."""

    def __init__(self, cache_dir, version, log=print, clock=time.time, enabled=True):
        self.cache_dir = cache_dir
        self.version = version or "?"
        self.log = log
        self.clock = clock
        self.enabled = bool(enabled)
        self.path = os.path.join(cache_dir, FILENAME) if cache_dir else None
        self.lock = threading.Lock()
        self.failed_specs = {}
        self._load()

    def _load(self):
        if not self.enabled or not self.path or not os.path.isfile(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
            if not isinstance(d, dict) or not isinstance(d.get("failed"), dict):
                return
            if d.get("version") != self.version:
                # converter update: ignore the old failures, retry every spec once. Replace the file under the new
                # version now, so the "converter changed" line is not repeated every session.
                self.log(f"nfsu2 prebuild: converter changed ({d.get('version')} -> {self.version}), "
                         f"retrying {len(d['failed'])} failed spec(s) once")
                self._save()
                return
            self.failed_specs = {str(k): v for k, v in d["failed"].items() if isinstance(v, dict)}
        except (OSError, ValueError, UnicodeDecodeError) as ex:      # noqa: BLE001 - a broken memo is no memo
            self.log(f"nfsu2 prebuild: failed-spec memo ignored ({str(ex)[:120]})")

    def _save(self):
        if not self.enabled or not self.path:
            return
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"version": self.version, "failed": self.failed_specs}, fh, sort_keys=True)
            os.replace(tmp, self.path)
        except OSError as ex:                                        # noqa: BLE001 - memory still works this session
            self.log(f"nfsu2 prebuild: cannot write failed-spec memo ({str(ex)[:120]})")

    def failed(self, spec):
        """True -> this spec already failed with the current converter version: skip it (no converter run)."""
        with self.lock:
            return spec in self.failed_specs

    def error(self, spec):
        with self.lock:
            e = self.failed_specs.get(spec) or {}
            return str(e.get("error") or "")

    def record(self, spec, error):
        """Remember a failure. -> True when this is the first time (the caller may log its one line)."""
        with self.lock:
            first = spec not in self.failed_specs
            self.failed_specs[spec] = {"error": str(error)[:LOG_MAX], "at": int(self.clock())}
            if len(self.failed_specs) > MAX_ENTRIES:
                old = sorted(self.failed_specs.items(), key=lambda kv: kv[1].get("at", 0))
                for k, _v in old[:len(self.failed_specs) - MAX_ENTRIES]:
                    self.failed_specs.pop(k, None)
            self._save()
            return first

    def clear(self, spec):
        """A later successful build (e.g. a live request) makes the memo entry obsolete."""
        with self.lock:
            if self.failed_specs.pop(spec, None) is not None:
                self._save()
                return True
            return False

    def __len__(self):
        with self.lock:
            return len(self.failed_specs)


_MEMOS = {}


def memo_for(cache_dir, version, log=print, enabled=True):
    """One memo per (cache_dir, converter version) in this process: a version change inside a session (a converter
    update) gets a fresh view, so the spec is retried once."""
    key = (os.path.abspath(cache_dir) if cache_dir else None, version or "?")
    m = _MEMOS.get(key)
    if m is None:
        m = _MEMOS[key] = FailureMemo(cache_dir, version, log=log, enabled=enabled)
    return m
