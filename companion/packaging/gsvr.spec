# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec for the GSVR companion — ONE-FOLDER build with two executables sharing one runtime:
#   GSVR(.exe)      windowed GUI (console=False)       → gui.run_gui()
#   gsvr-cli(.exe)  console: companion CLI, `--run-converter tools/pack.py|modelpack.py`, `--selftest`, `--version`
# Both start companion/gsvr_main.py, which dispatches on argv / exe name. The converter tools are bundled twice:
# as modules (so PyInstaller pulls in their stdlib imports: argparse, wave, array, …) and as data files in
# _internal/tools/*.py (builder.py hashes them for the cache key; --run-converter executes them via runpy).
# One-folder (not one-file): faster start, no temp-dir unpacking, fewer antivirus false positives, and the
# self-updater can swap individual files.
#
# Build:  companion\packaging\build_windows.bat   (Windows)  ·  companion/packaging/build_linux.sh   (Linux)
# Output: companion/build/dist/GSVR/
import os

SPEC_DIR = os.path.abspath(SPECPATH)                    # companion/packaging
COMP = os.path.dirname(SPEC_DIR)                         # companion/
ROOT = os.path.dirname(COMP)                             # repo root
TOOLS = os.path.join(ROOT, "tools")
import sys
sys.path.insert(0, SPEC_DIR)
import toolfiles                                         # BUGS C-SYNC: entries + their tools/ imports, no hand list
TOOL_FILES = toolfiles.tool_files(TOOLS)
_miss = toolfiles.missing_imports(TOOLS, TOOL_FILES)
if _miss:
    raise SystemExit("gsvr.spec: converter modules not bundled: " + ", ".join(_miss))
# the W5+ engine tables and JASS compiler of w3pack_jvm.py: package tools/jvm (synced without its tests)
JVM_FILES = sorted(f for f in os.listdir(os.path.join(TOOLS, "jvm")) if f.endswith(".py") and not f.startswith("test_"))
COMPANION_MODULES = ["companion", "gui", "updater", "runtime", "version", "builder", "models", "prebuilt", "games", "steam",
                     "vdf", "logwatch", "selftest_update", "war3", "mapshare", "csshare", "plugins", "cachedir", "buildsched", "gamekeys", "rose", "rosefind", "rosebuild", "ro", "rofind",
                     "rose_conv_stub", "ro_conv_stub", "modules", "ed25519", "hostinfo", "i18n", "i18n_catalog", "i18n_catalog_worlds", "firstrun", "firstrun_ui", "ui_theme", "gui_sim", "tray", "updsched", "worlds", "saveio", "hl_sav",
                     "vendor", "vendor.pack_sdk", "vendor.pack_sdk.layouts", "vendor.pack_sdk.nfs", "vendor.pack_sdk.unitytex"]    # --selftest runs one stub ROSE build in a child (gsvr-cli --run-rose-build)
# w3pack.py decodes BLP (JPEG inside) with Pillow; the tools run via runpy, so PyInstaller must be told
PILLOW_MODULES = ["PIL", "PIL.Image", "PIL.ImageChops", "PIL.JpegImagePlugin", "PIL.BlpImagePlugin",
                  "PIL.ImageFont", "PIL.ImageDraw", "PIL.TgaImagePlugin", "PIL.PngImagePlugin"]   # HUD / menu fonts, previews
# tools/music.py decodes the CD music mp3s with the `miniaudio` wheel (dr_mp3, cffi extension). _cffi_backend is imported by the extension's C code only,
# so PyInstaller cannot see it. Without the package the frozen converter would silently build maps with no music: refuse (requirements-build.txt).
try:
    import miniaudio                                     # noqa: F401
except ImportError:
    raise SystemExit("gsvr.spec: the miniaudio package is not installed in the build venv (pip install -r companion/packaging/requirements-build.txt)")
MUSIC_MODULES = ["miniaudio", "_miniaudio", "_cffi_backend"]
# ROSE converter (companion/rose_conv, BYOG: builds the RPG1 packs from the player's own ROSE install; docs/design/rose_companion_build.md).
# The converter modules import each other as top-level names (rose_conv/__init__ puts its folder on sys.path), several only inside functions:
# every module of SOURCE_HASHES is a hidden import, rose_conv/ is on pathex so PyInstaller finds them. test_rose_packaging.py guards this list.
ROSE_CONV = os.path.join(COMP, "rose_conv")
with open(os.path.join(ROSE_CONV, "SOURCE_HASHES"), encoding="utf-8") as _f:
    ROSE_MODULES = ["rose_conv", "rose_qglob", "rose_skilltips", "rose_npcskills", "rose_music", "rose_skillvis", "rose_zonerow", "rose_cartvis", "rose_aidrop", "rose_aispeech", "rose_clanmat", "rose_look", "rose_projectiles", "rose_skillsnd"] + [os.path.splitext(ln.split()[-1])[0] for ln in _f.read().splitlines() if ln.strip()]
ROSE_DATA = [(os.path.join(ROSE_CONV, f), "rose_conv") for f in ("VERSION_SOURCE", "lobby_default.json")]
# Ragnarok converter (companion/ro_conv, BYOG: map + Novice sprites from the player's own data.grf; docs/design/ro_pack.md, ro_sprites.md). A real package
# (relative imports); it reuses rpg1 / rosedds of rose_conv (already bundled through ROSE_MODULES + the rose_conv pathex). rosebuild flavor RO imports "ro_conv".
RO_MODULES = ["ro_conv", "ro_conv.api", "ro_conv.grf", "ro_conv.rofmt", "ro_conv.img", "ro_conv.mappack", "ro_conv.sprite", "ro_conv.mobsets", "ro_conv.jobmobsets", "ro_conv.__main__"]
_ro_missing = [m for m in RO_MODULES if not os.path.isfile(os.path.join(COMP, *m.split(".")) + ".py") and not os.path.isfile(os.path.join(COMP, m, "__init__.py"))]
if _ro_missing:
    raise SystemExit("gsvr.spec: ro_conv modules missing: " + ", ".join(_ro_missing))
# Unity games (companion/unitygame.py imports UnityPy lazily inside functions, so PyInstaller cannot see it): UnityPy + native decoders + resource files.
# Refuse to build without them - beta.9 shipped without and the CloverPit pack failed ('UnityPy is required').
UNITY_PKGS = ["UnityPy", "texture2ddecoder", "etcpak", "astc_encoder", "brotli", "lz4", "archspec", "attrs", "fmod_toolkit", "pyfmodex", "fsspec", "tpk_ar", "TypeTreeGeneratorAPI"]
from PyInstaller.utils.hooks import collect_all
UNITY_DATAS, UNITY_BINARIES, UNITY_HIDDEN = [], [], []
for _pkg in UNITY_PKGS:
    try:
        _d, _b, _h = collect_all(_pkg)
    except Exception as _e:                                # noqa: BLE001
        raise SystemExit("gsvr.spec: cannot collect %s (pip install -r companion/packaging/requirements-build.txt): %s" % (_pkg, _e))
    UNITY_DATAS += _d; UNITY_BINARIES += _b; UNITY_HIDDEN += _h
UNITY_HIDDEN += ["numpy"]   # lazy import in unitygame (icon renders, Alpha8 atlases); PyInstaller's own numpy hook, NOT collect_all (pulls numpy.distutils -> alias error)
if not any(h == "UnityPy" or h.startswith("UnityPy.") for h in UNITY_HIDDEN):
    raise SystemExit("gsvr.spec: UnityPy was not collected")
# Per-game profiles (unitygame.PROFILE_DIR = <module dir>/unitygame_profiles = _internal/unitygame_profiles when frozen). beta.9 staging shipped without
# them: the CloverPit pack had no PROF (lever, grid, HUD, screen layers, extra textures) and no DATA/TEXT/FONT (TypeTreeGeneratorAPI missing) -> unplayable.
UNITY_PROFILES = [(os.path.join(COMP, "unitygame_profiles", f), "unitygame_profiles")
                  for f in sorted(os.listdir(os.path.join(COMP, "unitygame_profiles"))) if f.endswith(".json")]
if not any(os.path.basename(src) == "cloverpit.json" for src, _ in UNITY_PROFILES):
    raise SystemExit("gsvr.spec: companion/unitygame_profiles/cloverpit.json missing")
# Optional plug-in modules (companion/plugins.py): the folders of GSVR_PRIVATE_MODULES (first entry) or <repo>/private_modules are bundled as DATA
# under _internal/private_modules/<name>/ and loaded from there at start (never as PYZ modules: a module finds its own tools/ next to its file).
# A public build has none of them. The built tree is inspected by tools/scrub_gate.py before anything is published.
PLUGIN_DATAS, PLUGIN_HIDDEN = [], []
_pm = (os.environ.get("GSVR_PRIVATE_MODULES") or "").split(os.pathsep)[0] or os.path.join(ROOT, "private_modules")
if os.path.isdir(_pm):
    import json as _json
    for _name in sorted(os.listdir(_pm)):
        _mf = os.path.join(_pm, _name, "module.json")
        if _name.startswith((".", "_")) or not os.path.isfile(_mf):
            continue
        with open(_mf, encoding="utf-8") as _fh:
            PLUGIN_HIDDEN += list(_json.load(_fh).get("hidden_imports") or [])
        for _dp, _dn, _fn in os.walk(os.path.join(_pm, _name)):
            _dn[:] = [d for d in _dn if d not in ("__pycache__", "tests", ".git")]
            for _f in _fn:
                if _f.endswith((".pyc", ".pyo")) or _f == ".DS_Store" or _f.startswith("test_"):
                    continue
                _src = os.path.join(_dp, _f)
                PLUGIN_DATAS.append((_src, os.path.join("private_modules", os.path.relpath(_dp, _pm))))
# UE Viewer (umodel, MIT) for the UT2004 skeletal meshes (weapon viewmodels, bot characters): _internal/tools/umodel/{umodel.exe,SDL2.dll,LICENSE.txt}.
# Staged by companion/packaging/stage_umodel.sh into <repo>/tools/umodel (git-ignored). A Windows build without it made the 2026-12-06 UT2004 packs fall back
# to placeholders (54 prefabs, no bots / viewmodels) - so a Windows build fails here unless GSVR_ALLOW_NO_UMODEL=1.
UMODEL_DIR = os.path.join(TOOLS, "umodel")
UMODEL_DATAS = [(os.path.join(UMODEL_DIR, f), "tools/umodel") for f in ("umodel.exe", "SDL2.dll", "LICENSE.txt") if os.path.isfile(os.path.join(UMODEL_DIR, f))]
if sys.platform == "win32" and not any(os.path.basename(d[0]) == "umodel.exe" for d in UMODEL_DATAS) and not os.environ.get("GSVR_ALLOW_NO_UMODEL"):
    raise SystemExit("gsvr.spec: tools/umodel/umodel.exe missing (run companion/packaging/stage_umodel.sh) - UT2004 packs would have no weapon / bot models")
ICON = os.path.join(SPEC_DIR, "gsvr.ico")                # optional: drop a gsvr.ico here
icon = ICON if os.path.isfile(ICON) else None

a = Analysis(
    [os.path.join(COMP, "gsvr_main.py")],
    pathex=[COMP, TOOLS, os.path.join(COMP, "rose_conv")],
    binaries=UNITY_BINARIES,
    datas=[(os.path.join(TOOLS, f), "tools") for f in TOOL_FILES] + [(os.path.join(TOOLS, "jvm", f), "tools/jvm")
                                                                    for f in JVM_FILES]
          + [(os.path.join(TOOLS, f), "tools") for f in ("nfsu2_SOURCE.txt",) if os.path.isfile(os.path.join(TOOLS, f))]   # cache key of the nfsu2 packs (nfsu2.source_version)
          + PLUGIN_DATAS + UMODEL_DATAS
          + [(os.path.join(COMP, "README.md"), ".")] + ROSE_DATA + UNITY_DATAS + UNITY_PROFILES + ([(ICON, ".")] if icon else []),   # gsvr.ico: tray + window icon at runtime (ui_theme.icon_path)
    hiddenimports=COMPANION_MODULES + [os.path.splitext(f)[0] for f in TOOL_FILES]
                  + ["jvm"] + ["jvm." + os.path.splitext(f)[0] for f in JVM_FILES if f != "__init__.py"] + ["tkinter", "tkinter.ttk",
                                                                                    "tkinter.messagebox"] + PILLOW_MODULES + MUSIC_MODULES + ROSE_MODULES + RO_MODULES + UNITY_HIDDEN + PLUGIN_HIDDEN,
    hookspath=[],
    runtime_hooks=[],
    excludes=["unittest", "pydoc_data", "test", "lib2to3", "idlelib", "ensurepip", "distutils", "setuptools", "pip"],
    noarchive=False,
)
# Tcl/Tk data the GUI never uses: time zones (609 files), message catalogs (English fallback is built in) → ~750 files
# fewer in the install (the encodings stay: Tcl needs them for file names / console I/O)
DROP = ("_tcl_data/tzdata", "_tcl_data/msgs", "_tk_data/msgs", "_tk_data/demos", "_tk_data/images")
a.datas = [d for d in a.datas if not d[0].replace(os.sep, "/").startswith(DROP)]

pyz = PYZ(a.pure)

# -X utf8 for the frozen interpreter (converter + companion output must not depend on the console code page).
utf8 = [("X utf8", None, "OPTION")]

gui = EXE(pyz, a.scripts, utf8, exclude_binaries=True, name="GSVR", console=False, icon=icon,
          upx=False, strip=False, debug=False, bootloader_ignore_signals=False, disable_windowed_traceback=False)
cli = EXE(pyz, a.scripts, utf8, exclude_binaries=True, name="gsvr-cli", console=True, icon=icon,
          upx=False, strip=False, debug=False)
coll = COLLECT(gui, cli, a.binaries, a.datas, strip=False, upx=False, name="GSVR")
