"""Local cache envelopes. Plaintext is exposed only through in-memory readers.

This is friction against casual redistribution, not proof of purchase or DRM.
Legacy plaintext is enrolled only by a builder with a present source install.
"""
import builtins
import ctypes
import functools
import inspect
import io
import json
import os
from pathlib import Path
import secrets
import re
import struct
import tempfile
import threading
import hashlib


MAGIC = b'GSVRENC1'
# MODERATE protection (beta.21): encryption at rest is OPT-IN (GSVR_CACHE_ENCRYPT=1). Default = plaintext caches,
# byte-identical to beta.20. Already-encrypted envelopes (opt-in users) stay readable either way.
ENCRYPT = os.environ.get('GSVR_CACHE_ENCRYPT', '').strip().lower() in ('1', 'true', 'yes')
MIN_KEY_FILE = 1            # plausible key file = non-empty (and, once recorded, the same size); no hashing / mtime
_LOCK = threading.RLock()
_KEY = None
KEY_SUFFIXES = {'.exe', '.dll', '.idx', '.vfs', '.grf', '.pak', '.wad', '.bsp',
                '.mpq', '.mdl', '.wav', '.mix', '.assets', '.unity3d', '.u', '.ut2', '.bin', '.bun'}


class CacheDenied(RuntimeError):
    pass


def _cipher():
    # Converter-only processes can import pack writers without loading crypto.
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise CacheDenied('cache encryption requires cryptography; install companion/requirements.txt') from e
    return AESGCM(key())


def _dpapi(data, decrypt=False):
    """CurrentUser protection; deliberately never CRYPTPROTECT_LOCAL_MACHINE."""
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buf = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dest = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest)):
        raise CacheDenied('cache key unavailable for this Windows user/machine')
    try:
        return ctypes.string_at(dest.data, dest.size)
    finally:
        kernel.LocalFree(dest.data)


def key():
    global _KEY
    with _LOCK:
        if _KEY is None:
            profile = (Path(os.environ.get('APPDATA', str(Path.home()))) / 'GSVR'
                       if os.name == 'nt' else Path.home() / '.config' / 'gsvr')
            profile.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = profile / 'cache-key-v1'
            if not path.exists():
                raw = secrets.token_bytes(32)
                stored = _dpapi(raw) if os.name == 'nt' else raw
                # Atomic publication prevents concurrent companion starts reading a partial key.
                fd, temp = tempfile.mkstemp(prefix='.cache-key-', dir=profile)
                try:
                    with os.fdopen(fd, 'wb') as f:
                        f.write(stored)
                        f.flush()
                        os.fsync(f.fileno())
                    try:
                        os.link(temp, path)
                    except FileExistsError:
                        pass
                finally:
                    os.unlink(temp)
            raw = path.read_bytes()
            _KEY = _dpapi(raw, True) if os.name == 'nt' else raw
            if len(_KEY) != 32:
                _KEY = None
                raise CacheDenied('invalid local cache key; restore your profile or rebuild the cache')
        return _KEY


def _file_stamp(path):
    """Light stamp: size only (no content hashing, no mtime)."""
    return [os.path.getsize(path)]


def fingerprint(root):
    if not root:
        raise CacheDenied('source install missing; select your own installed game')
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        raise CacheDenied('source install missing; restore your own game install')
    paths = []
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not os.path.islink(os.path.join(folder, d)))
        for name in sorted(names):
            p = os.path.join(folder, name)
            if (Path(name).suffix.lower() in KEY_SUFFIXES or name.lower() == 'globalgamemanagers' or re.fullmatch(r'level[0-9]+', name)) and not os.path.islink(p):
                paths.append(os.path.relpath(p, root))
    # Key archives/executables first, then a deterministic bounded sample of asset files.
    paths.sort(key=lambda p: (Path(p).suffix.lower() not in {'.exe', '.idx', '.grf', '.pak', '.mpq'}, p))
    paths = paths[:32]
    if not paths or not any(os.path.getsize(os.path.join(root, p)) >= MIN_KEY_FILE for p in paths):
        raise CacheDenied('source install empty or unrecognized; select your own installed game')
    return {'root': root, 'files': {p: _file_stamp(os.path.join(root, p)) for p in paths}}


_FP_MEMO = {}
FP_TTL = 300.0


def fingerprint_cached(root):
    """fingerprint() memoised per normalised install root: reused for FP_TTL seconds while verify() (<=32 stats)
    still passes; any miss/mismatch/missing install falls back to the full walk (which raises as before)."""
    import time
    if not root:
        return fingerprint(root)
    key = os.path.realpath(root)
    now = time.monotonic()
    with _LOCK:
        hit = _FP_MEMO.get(key)
    if hit and now - hit[0] < FP_TTL:
        try:
            verify(hit[1])
            return hit[1]
        except CacheDenied:
            pass
    source = fingerprint(root)
    with _LOCK:
        _FP_MEMO[key] = (now, source)
    return source


def verify(source):
    try:
        root = source['root']
        if not os.path.isdir(root) or not source['files']:
            raise ValueError()
        for rel, stamp in source['files'].items():
            if _file_stamp(os.path.join(root, rel))[0] != stamp[0]:     # old 3-element stamps: size is compared only
                raise ValueError()
    except (OSError, KeyError, TypeError, ValueError):
        raise CacheDenied('source install missing or changed; restore it or rebuild from your own copy') from None


def _decode(raw, require_source=False):
    try:
        payload = _cipher().decrypt(raw[8:20], raw[20:], MAGIC)
        n, = struct.unpack('<I', payload[:4])
        source = json.loads(payload[4:4+n])
        if require_source and source is not None:
            verify(source)
        elif require_source:
            raise CacheDenied('pack has no source-install record; prepare it from your own game install')
        return source, payload[4+n:]
    except CacheDenied:
        raise
    except Exception as e:
        raise CacheDenied('cache belongs to another user/machine or is damaged; rebuild from your own copy') from e


def _is_enc(path):
    try:
        with builtins.open(path, 'rb') as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def protect(path, source=None):
    """Atomic, idempotent enrollment; never refresh an existing envelope's fingerprint.
    Without ENCRYPT (default) plaintext caches are left untouched; the ownership check already ran in fingerprint()."""
    if not ENCRYPT and not _is_enc(path):
        return
    with _LOCK:
        raw = Path(path).read_bytes()
        if raw.startswith(MAGIC):
            recorded, plaintext = _decode(raw)
            if recorded is not None:
                verify(recorded)
                return
            if source is None:
                return
            raw = plaintext                 # enroll an encrypted legacy cache hit
        if source is not None:
            verify(source)
        meta = json.dumps(source, sort_keys=True, separators=(',', ':')).encode()
        nonce = secrets.token_bytes(12)
        blob = MAGIC + nonce + _cipher().encrypt(nonce, struct.pack('<I', len(meta)) + meta + raw, MAGIC)
        fd, tmp = tempfile.mkstemp(prefix='.encrypted-', dir=os.path.dirname(os.path.abspath(path)))
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def open_cache(path, mode='r', *args, **kwargs):
    """Internal reader: permit converter inputs and old plaintext pending migration."""
    f = builtins.open(path, mode, *args, **kwargs)
    if mode == 'rb':
        head = f.read(len(MAGIC))
        f.seek(0)
        if head == MAGIC:
            try:
                return io.BytesIO(_decode(f.read())[1])
            finally:
                f.close()
    return f


def served(path):
    """No raw/prebuilt bypass at the HTTP boundary, even for an already-hot slot."""
    with builtins.open(path, 'rb') as fh:
        head = fh.read(len(MAGIC))
    if not head.startswith(MAGIC):
        if ENCRYPT:
            raise CacheDenied('pack has no source-install record; prepare it from your own game install')
        return builtins.open(path, 'rb')    # moderate default: plaintext cache, served byte-identical to beta.20 - STREAMED from disk (no whole-file copy in memory)
    return io.BytesIO(_decode(Path(path).read_bytes(), require_source=True)[1])


def size(path):
    with open_cache(path, 'rb') as f:
        f.seek(0, 2)
        return f.tell()


def stream_size(f):
    pos = f.tell()
    f.seek(0, 2)
    result = f.tell()
    f.seek(pos)
    return result


def protected_build(fn):
    """Capture before conversion, check again before publishing; migrate cache hits in place."""
    signature = inspect.signature(fn)
    @functools.wraps(fn)
    def run(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        source = fingerprint_cached(bound.arguments.get('game_root') or bound.arguments.get('data_dir'))
        result = fn(*args, **kwargs)
        paths = [result.get('path')] + [p.get('path') if isinstance(p, dict) else p for p in result.get('parts', [])]
        for path in paths:
            if path:
                protect(path, source)
        return result
    return run


def inherit(path, parent):
    """Derived audio keeps the authenticated source record of its parent pack."""
    raw = Path(parent).read_bytes()
    if raw.startswith(MAGIC):
        source, _ = _decode(raw, require_source=True)
        protect(path, source)


def validate_reader(function, path):
    """Reuse a tool's path validator with memory-backed I/O, without mutating its module.

    These three NFS validators only use os.path.getsize and open. Converter
    source/version and validation arithmetic remain unchanged.
    """
    import types
    namespace = dict(function.__globals__, open=open_cache,
                     os=types.SimpleNamespace(path=types.SimpleNamespace(getsize=size)))
    return types.FunctionType(function.__code__, namespace)(path)


def migrate_directory(folder):
    """Encrypt recognized serving files before starting workers; never traverse work/source trees.

    Old caches have no historical source record. They stay unservable until a
    real builder enrolls them with a verified current install.
    """
    if not ENCRYPT or not folder or not os.path.isdir(folder):
        return
    suffixes = {'.bin', '.gup', '.pack', '.rpg1', '.gsm', '.gspv', '.gsn', '.wav'}
    magics = (b'GSV', b'W3P1', b'GSM1', b'GSPV', b'RPG1', b'GUP1', b'GSN', b'GSC1', b'RIFF',
              b'{"career":1,', b'{"gsnm":1,')
    for entry in os.scandir(folder):
        if entry.is_file(follow_symlinks=False) and Path(entry.name).suffix.lower() in suffixes:
            with builtins.open(entry.path, 'rb') as f:
                head = f.read(32)
            if head.startswith(MAGIC):
                continue
            # Event catalogues are JSON in .gsn files, not user settings.
            if head.startswith(magics) or (entry.name.startswith('nfsu2-events-') and head.startswith(b'{')):
                protect(entry.path)
