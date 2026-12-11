"""Local Windows shutdown events; never terminate a process or contact a server."""
import ctypes
from ctypes import wintypes
import hashlib
import os
import time


def kernel():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CreateEventW.restype = wintypes.HANDLE
    k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    k.SetEvent.argtypes = [wintypes.HANDLE]
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    return k


def identity(pid):
    k = kernel()
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        path, n = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k.QueryFullProcessImageNameW(h, 0, path, ctypes.byref(n)) or not k.GetProcessTimes(h, *[ctypes.byref(t) for t in times]):
            return None
        return [pid, os.path.normcase(os.path.realpath(path.value)), (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime]
    finally:
        k.CloseHandle(h)


def under_root(path, root):
    try:
        return os.path.commonpath([os.path.normcase(os.path.realpath(path)), os.path.normcase(os.path.realpath(root))]) == os.path.normcase(os.path.realpath(root))
    except ValueError:
        return False


def siblings(root):
    pids = (wintypes.DWORD * 65536)()
    used = wintypes.DWORD()
    if not ctypes.WinDLL('psapi').EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used)):
        raise OSError('Cannot enumerate update blockers')
    return [p for pid in pids[:used.value // ctypes.sizeof(wintypes.DWORD)]
            if pid != os.getpid() and (p := identity(pid)) and under_root(p[1], root)]


def event(root, pid=None):
    digest = hashlib.sha256(os.path.normcase(os.path.realpath(root)).encode()).hexdigest()[:24]
    return kernel().CreateEventW(None, True, False, f'Local\\GSVR-update-{digest}-{pid or os.getpid()}')


def requested(handle):
    return kernel().WaitForSingleObject(handle, 0) == 0


def wait(pids, timeout, alive=None, sleep=time.sleep, clock=time.monotonic):
    alive = alive or (lambda p: identity(p[0]) == p)
    deadline = clock() + timeout
    while any(alive(p) for p in pids):
        if clock() >= deadline:
            return False
        sleep(0.2)
    return True


def request_exit(root, timeout=5):
    pids = siblings(root)
    handles = []
    try:
        for p in pids:
            if identity(p[0]) == p:
                h = event(root, p[0])
                handles.append(h)
                kernel().SetEvent(h)
        wait(pids, timeout)
    finally:
        for h in handles:
            kernel().CloseHandle(h)
    return pids
