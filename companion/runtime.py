"""Where am I running? Source install (python + companion/*.py + tools/*.py) or a frozen PyInstaller build.

Frozen layout (one-folder build, see packaging/gsvr.spec):
    GSVR/GSVR.exe          windowed GUI           (Linux: GSVR/GSVR)
    GSVR/gsvr-cli.exe      console: companion, converter, selftest   (Linux: GSVR/gsvr-cli)
    GSVR/_internal/        python runtime + tools/*.py (data, hashed for the cache key and run by --run-converter)
    GSVR/gsvr-manifest.txt list of shipped files (updater: stale-file cleanup)

A frozen build has no python interpreter to run `python -I tools/pack.py`, so every "run a python script"
goes through `gsvr-cli --run-converter <tools/pack.py|tools/modelpack.py> ARGS` (gsvr_main.py), which runs
the bundled script in-process. UTF-8 mode is set by the spec (X utf8) and again by gsvr_main (stream reconfigure).
"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = bool(getattr(sys, "frozen", False))
WIN = sys.platform == "win32"
EXE_SUFFIX = ".exe" if WIN else ""
GUI_EXE = "GSVR" + EXE_SUFFIX
CLI_EXE = "gsvr-cli" + EXE_SUFFIX
CONVERTERS = ("pack.py", "modelpack.py", "w3pack.py", "previewpack.py", "zfix_pack.py", "nfsu2_pack.py", "nfsu2_sound.py", "nfsu2_art.py", "nfsu2_music.py", "nfsu2_career.py", "ut2004_pack.py", "gtavc_pack.py")          # the only scripts --run-converter will execute


def converter_dirs():
    """folders --run-converter may run scripts from: the core tools/ + the tools/ of loaded plug-in modules (plugins.py)"""
    import plugins
    return (tools_dir(),) + plugins.converter_dirs()


def converter_names():
    import plugins
    return CONVERTERS + plugins.converters()


def install_root():
    """Folder the updater swaps files in. Frozen: the folder with GSVR.exe. Source: the folder with companion/ + tools/."""
    if FROZEN:
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(HERE)


def bundle_dir():
    """Frozen: PyInstaller's data dir (_internal/ on PyInstaller 6). Source: same as install_root()."""
    if FROZEN:
        return getattr(sys, "_MEIPASS", install_root())
    return install_root()


def tools_dir():
    return os.path.join(bundle_dir(), "tools")


def cli_exe():
    """Console executable of a frozen build (used for the companion process and the converter)."""
    return os.path.join(install_root(), CLI_EXE)


def gui_exe():
    return os.path.join(install_root(), GUI_EXE)


def console_python():
    """The console interpreter (pythonw has no stdout → the companion must run under python.exe)."""
    exe = sys.executable
    if WIN and os.path.basename(exe).lower() == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.isfile(cand):
            exe = cand
    return exe


def companion_argv():
    """argv prefix that starts the companion CLI as a child process."""
    if FROZEN:
        return [cli_exe(), "--companion"]
    return [console_python(), "-X", "utf8", "-I", "-u", os.path.join(HERE, "companion.py")]


def script_prefix(frozen=None):
    """Converter command template prefix: how {python} runs {converter}."""
    frozen = FROZEN if frozen is None else frozen
    return "{python} --run-converter {converter}" if frozen else "{python} -I {converter}"


def script_argv(python, script, *args, frozen=None):
    """argv to run a converter script directly (for --help / --version probes)."""
    frozen = FROZEN if frozen is None else frozen
    if frozen:
        return [python, "--run-converter", script, *args]
    return [python, "-X", "utf8", "-I", script, *args]


def install_kind():
    return "frozen" if FROZEN else "source"


# maintainer 2026-10-23: a conversion must never take the PC from VRChat / SteamVR. The converter (and its bake pool,
# which inherits the priority) runs below normal priority: Windows BELOW_NORMAL_PRIORITY_CLASS, elsewhere nice +10.
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def _nice():
    try:
        os.nice(10)
    except (AttributeError, OSError):
        pass


BUILD_THREADS = 2          # comp-throttle: numeric libraries inside a converter (numpy / BLAS / OpenMP) use at most this many threads


def build_env(base=None):
    """environment of a converter subprocess: the parent's, with the thread pools of the numeric libraries capped at BUILD_THREADS
    (a build must not take every core from VRChat; the converters themselves are single-process)."""
    env = dict(os.environ if base is None else base)
    for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        env[k] = str(BUILD_THREADS)
    return env


CONV_MEM_MB_DEFAULT = 8192      # a converter child (pack build / zfix pass) may use this much memory in total (2026-12-02: a zfix pass on a 277k-triangle track took 22 GB working set on a 32 GB PC)


def conv_mem_limit_mb():
    """memory cap of one converter child in MB (env GSVR_CONV_MEM_MB, 0 = no cap)"""
    try:
        return max(0, int(os.environ.get("GSVR_CONV_MEM_MB", CONV_MEM_MB_DEFAULT)))
    except ValueError:
        return CONV_MEM_MB_DEFAULT


def limit_child_memory(proc, mb=None):
    """Windows: put the started child into a Job Object with a job memory limit (+ kill on close): allocations past the cap fail inside the child
    (MemoryError) instead of the PC running out of memory. Other platforms / any error: no cap, False. The job handle lives as long as proc.
    Call right after Popen (the child has not allocated anything yet)."""
    mb = conv_mem_limit_mb() if mb is None else mb
    if sys.platform != "win32" or not mb or proc is None:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class IOC(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("a", "b", "c", "d", "e", "f")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IOC), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return False
        info = EXT()
        info.Basic.LimitFlags = 0x200 | 0x2000          # JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        info.JobMemoryLimit = int(mb) * 1024 * 1024
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return False
        if not k32.AssignProcessToJobObject(job, int(proc._handle)):
            k32.CloseHandle(job)
            return False
        proc._gsvr_job = job                            # keep the handle open: closing it kills the child
        return True
    except Exception:                                   # noqa: BLE001 - never break a build because the cap could not be set
        return False


def low_priority_kwargs():
    """subprocess.run / Popen keyword arguments that start the child below normal priority (and with capped thread pools)."""
    if sys.platform == "win32":
        return {"creationflags": BELOW_NORMAL_PRIORITY_CLASS, "env": build_env()}
    return {"preexec_fn": _nice, "env": build_env()}

