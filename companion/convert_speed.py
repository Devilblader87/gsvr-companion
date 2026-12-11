"""Explicit conversion resource policy. No converter format or cache keys depend on this setting."""
import json
import math
import os
import subprocess
import sys

LEVELS = ("eco", "balanced", "max")
DEFAULT = "default"        # beta.19 policy: automatic (1 while VRChat/another game runs). Not a user level.


def normalize(value):
    return value if isinstance(value, str) and value in LEVELS + (DEFAULT,) else DEFAULT


def load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return normalize(data.get("convert_speed")) if isinstance(data, dict) else DEFAULT
    except (OSError, ValueError):
        return DEFAULT


def save(path, level):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump({"convert_speed": normalize(level)}, fh)
    os.replace(path + ".tmp", path)


def is_level(value):
    """True only for a level the user explicitly chose; DEFAULT keeps the beta.19 policy."""
    return value in LEVELS


def workers(level, cores, free_gb, total_gb=None, vrchat_running=False):
    """Admission budget; unknown memory/CPU is conservative. Max still reserves memory."""
    try:
        cores, free = int(cores), float(free_gb)
        if cores < 1 or not math.isfinite(free) or free <= 0:
            return 1
    except (ValueError, TypeError, OverflowError):
        return 1
    level = normalize(level)
    if level == DEFAULT:
        import buildsched                       # runtime import: buildsched imports this module
        return buildsched.worker_count(cores, free, bool(vrchat_running), buildsched.MAX_WORKERS)
    target = min(2, cores - 2) if level == "eco" else min(4, cores - 2) if level == "balanced" else cores - 1
    if level != "max" and total_gb is not None:
        try:
            if float(total_gb) < 16:
                target = min(target, 2)
        except (ValueError, TypeError):
            pass
    return max(1, min(target, int(free / 1.5)))


def set_priority(proc, level):
    """Best effort for our converter child only. POSIX cannot raise an already niced child."""
    try:
        if sys.platform == "win32":
            import ctypes
            fn = ctypes.windll.kernel32.SetPriorityClass
            fn.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            fn.restype = ctypes.c_int
            return bool(fn(int(proc._handle), 0x20 if level == "max" else 0x4000))
        os.setpriority(os.PRIO_PROCESS, proc.pid, 0 if level == "max" else 10)
        return True
    except (OSError, AttributeError):
        return False


class GameProbe:
    """Read-only process-name check, cached by buildsched.ProcessProbe. Never exposes process arguments."""
    @staticmethod
    def running():
        names = {"vrchat.exe", "hl.exe", "hl_linux", "speed2.exe", "ut2004.exe", "ut2004", "cloverpit.exe", "cloverpit"}
        if sys.platform == "win32":
            import csv
            r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace",
                               timeout=5, creationflags=0x08000000)
            if r.returncode:
                return False
            return any(row and row[0].lower() in names for row in csv.reader(r.stdout.splitlines()))
        r = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, text=True, errors="replace", timeout=5)
        return any(os.path.basename(line.strip()).lower() in names for line in r.stdout.splitlines())


def battery_hint():
    """Read-only battery presence; no power-plan or thermal control changes."""
    if sys.platform == "win32":
        try:
            import ctypes
            class Power(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                            ("reserved", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
            p = Power()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)) and p.flags != 255:
                return not bool(p.flags & 128)
        except (OSError, AttributeError):
            pass
    elif sys.platform == "darwin":
        try:
            r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, errors="replace", timeout=3)
            return "InternalBattery" in r.stdout
        except Exception:                               # noqa: BLE001  (a hint only: never breaks the GUI)
            pass
    return False
