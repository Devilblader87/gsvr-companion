"""Bounded process caches for immutable Unity scan results and parsed type trees.

Never hold the cache lock while loading: a scheduler-paused background scan must
not lock out a live request. Concurrent misses may duplicate work safely.
"""
import copy
import functools
import os
import threading
from collections import OrderedDict
from buildcheckpoint import checkpoint


def fingerprint(root):
    root = os.path.realpath(root)
    files = []
    for directory, dirs, names in os.walk(root):
        checkpoint()
        dirs.sort()
        for name in sorted(names):
            checkpoint()
            path = os.path.join(directory, name)
            stat = os.stat(path)
            files.append((os.path.relpath(path, root), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
    return root, tuple(files)


def cached_scan(function):
    cache, lock = OrderedDict(), threading.Lock()

    @functools.wraps(function)
    def wrapped(data_dir, *args, **kwargs):
        key = (fingerprint(data_dir), args, tuple(sorted(kwargs.items())))
        with lock:
            if key in cache:
                cache.move_to_end(key)
                return copy.deepcopy(cache[key])
        result = function(data_dir, *args, **kwargs)
        with lock:
            cache[key] = copy.deepcopy(result)
            while len(cache) > 4:
                cache.popitem(last=False)
        return result
    wrapped.cache_clear = cache.clear
    return wrapped


# Cache parsed nodes, not native generator instances or live asset readers.
# Each build retains its own reader/generator state and diagnostics.
_nodes, _lock = OrderedDict(), threading.Lock()


def parsed_nodes(key, load):
    with _lock:
        if key in _nodes:
            _nodes.move_to_end(key)
            return copy.deepcopy(_nodes[key])
    value = load()
    try:
        saved = copy.deepcopy(value)
    except (TypeError, ValueError):
        # Some UnityPy native node versions cannot be cloned. Preserve the
        # working uncached reader instead of losing the object's type tree.
        return value
    with _lock:
        _nodes[key] = saved
        while len(_nodes) > 512:
            _nodes.popitem(last=False)
    return value


# ───────────────────────── persistent type database (parsed type trees on disk) ─────────────────────────
# One JSON file per game version in <companion cache>/typetree/. The key hashes the game's Managed/*.dll names + sizes + mtimes, the Unity
# version, the generator backend and TYPEDB_FORMAT. A class is stored as the raw node list (UnityPy TypeTreeNode.to_dict_list) of the
# generator, BEFORE the converter's layout repairs, so the repaired tree that is read back is the same one the generator would have produced.
# A missing, corrupt, foreign or older-format file is ignored (never an error) and rebuilt; writes are atomic (tmp + os.replace).
import hashlib
import json
import time

TYPEDB_FORMAT = 1
_PROTOCOL = "gsvr-typedb"


def typedb_key(dll_dir, unity_version, backend="primary"):
    """sha256 over the converter's cache format, backend, Unity version and the (name, size, mtime_ns) of every *.dll of dll_dir."""
    items = []
    try:
        for name in sorted(os.listdir(dll_dir)):
            if name.lower().endswith(".dll") and not name.startswith("._"):
                st = os.stat(os.path.join(dll_dir, name))
                items.append((name, st.st_size, st.st_mtime_ns))
    except OSError:
        return ""
    blob = json.dumps([_PROTOCOL, TYPEDB_FORMAT, str(backend), str(unity_version), items], separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


_FLAT_KEYS = ("m_Level", "m_Type", "m_Name", "m_ByteSize", "m_Version", "m_TypeFlags", "m_VariableCount", "m_Index", "m_MetaFlag", "m_RefTypeHash")


def flat_nodes(root):
    """node tree -> flat pre-order list of plain dicts (JSON-able, deep-copyable; UnityPy's own to_dict_list keeps native child
    nodes inside the dicts, which neither json nor copy can handle). TypeTreeNode.from_list(flat_nodes(x)) rebuilds the same tree."""
    out = []
    stack = [root]
    while stack:
        n = stack.pop()
        out.append({k: getattr(n, k) for k in _FLAT_KEYS if getattr(n, k, None) is not None})
        stack.extend(reversed(list(n.m_Children)))
    return out


class TypeDb:
    """Persistent parsed-type-tree store of ONE game version (key from typedb_key). Thread-safe; get / put never raise."""

    def __init__(self, directory, key):
        self.directory, self.key = directory, key
        self.path = os.path.join(directory, "typetree-%s.json" % key[:32]) if directory else ""      # no directory: memory only
        self._lock = threading.Lock()
        self._classes = {}
        self._loaded = False
        self._dirty = 0
        self.loaded_from_disk = 0

    @staticmethod
    def _name(asm, full):
        return "%s\x00%s" % (asm, full)

    def _read_file(self):
        """-> {class: node dict list} of a VALID file for this key, else {} (corrupt / foreign / old format are ignored)."""
        if not self.path:
            return {}
        try:
            with open(self.path, "rb") as fh:
                doc = json.loads(fh.read().decode("utf-8"))
            if (not isinstance(doc, dict) or doc.get("protocol") != _PROTOCOL or doc.get("format") != TYPEDB_FORMAT
                    or doc.get("key") != self.key or not isinstance(doc.get("classes"), dict)):
                return {}
            out = {}
            for name, nodes in doc["classes"].items():
                if (isinstance(name, str) and isinstance(nodes, list) and nodes
                        and all(isinstance(n, dict) and "m_Level" in n and "m_Type" in n and "m_Name" in n for n in nodes)):
                    out[name] = nodes
            return out
        except (OSError, ValueError, UnicodeDecodeError, RecursionError):
            return {}

    def _ensure_loaded(self):
        if not self._loaded:
            self._classes = self._read_file()
            self.loaded_from_disk = len(self._classes)
            self._loaded = True

    def get(self, asm, full):
        with self._lock:
            self._ensure_loaded()
            nodes = self._classes.get(self._name(asm, full))
        return copy.deepcopy(nodes) if nodes is not None else None

    def put(self, asm, full, nodes):
        with self._lock:
            self._ensure_loaded()
            self._classes[self._name(asm, full)] = copy.deepcopy(nodes)
            self._dirty += 1

    def pending(self):
        return self._dirty

    def flush(self):
        """write new classes (merged with what another process wrote meanwhile). Returns True when a file was written."""
        with self._lock:
            if not self._dirty or not self.path:
                return False
            self._ensure_loaded()
            merged = self._read_file()
            merged.update(self._classes)
            self._classes = merged
            doc = dict(protocol=_PROTOCOL, format=TYPEDB_FORMAT, key=self.key, written=int(time.time()), classes=merged)
            tmp = "%s.%d.%d.tmp" % (self.path, os.getpid(), threading.get_ident())
            try:
                os.makedirs(self.directory, exist_ok=True)
                with open(tmp, "wb") as fh:
                    fh.write(json.dumps(doc, separators=(",", ":"), sort_keys=True).encode("utf-8"))
                os.replace(tmp, self.path)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                return False
            self._dirty = 0
            return True


_dbs, _dbs_lock = {}, threading.Lock()
_disk_dir = [os.environ.get("GSVR_TYPEDB_DIR", "")]


def set_typedb_dir(directory):
    """folder of the persistent type database ('' = disabled). build_cached points it at <cache dir>/typetree."""
    _disk_dir[0] = directory or ""


def typedb_for(key):
    """the shared TypeDb of a key in this process: persistent when a directory is set, otherwise memory-only (still shared by every
    level of the process). None for an empty key."""
    if not key:
        return None
    k = (os.path.abspath(_disk_dir[0]) if _disk_dir[0] else "", key)
    with _dbs_lock:
        db = _dbs.get(k)
        if db is None:
            if len(_dbs) >= 8:
                _dbs.pop(next(iter(_dbs)))
            db = _dbs[k] = TypeDb(os.path.abspath(_disk_dir[0]) if _disk_dir[0] else "", key)
        return db


def flush_typedbs():
    with _dbs_lock:
        dbs = list(_dbs.values())
    for db in dbs:
        db.flush()


# Single-flight for parsed_nodes: a second thread asking for a class that another thread is generating right now waits for it
# instead of generating it again. The wait is bounded (and calls the scheduler checkpoint), so a paused background build can never
# block a live request: after SINGLE_FLIGHT_WAIT_S the waiter generates the class itself.
SINGLE_FLIGHT_WAIT_S = 30.0
_inflight, _inflight_lock = {}, threading.Lock()


def parsed_nodes_single_flight(key, load, wait_s=None):
    wait_s = SINGLE_FLIGHT_WAIT_S if wait_s is None else wait_s
    with _lock:
        if key in _nodes:
            _nodes.move_to_end(key)
            return copy.deepcopy(_nodes[key])
    with _inflight_lock:
        ev = _inflight.get(key)
        owner = ev is None
        if owner:
            ev = _inflight[key] = threading.Event()
    if not owner:
        deadline = time.monotonic() + wait_s
        while not ev.wait(0.2):
            checkpoint()
            if time.monotonic() >= deadline:
                break
        with _lock:
            if key in _nodes:
                _nodes.move_to_end(key)
                return copy.deepcopy(_nodes[key])
        return parsed_nodes(key, load)                         # the owner failed / timed out: build it ourselves
    try:
        return parsed_nodes(key, load)
    finally:
        with _inflight_lock:
            _inflight.pop(key, None)
        ev.set()
