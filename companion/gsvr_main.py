"""Entry point of the frozen build (PyInstaller, packaging/gsvr.spec) — also works from source for testing.

    GSVR.exe                         GUI (default of the windowed exe)
    gsvr-cli.exe [companion args]    companion CLI (default of the console exe), same options as companion.py
    <exe> --gui                      GUI
    <exe> --companion [args]         companion CLI
    <exe> --run-converter <tools/pack.py|tools/modelpack.py> [args]
                                     run a bundled converter in-process (what `python -X utf8 -I tools/pack.py` is
                                     for a source install); only those two scripts from the bundled tools/ dir
    <exe> --run-rose-build NAME INSTALL OUT
                                     build one ROSE pack in this process (the companion's build child, rosebuild.py:
                                     @progress / @result / @error lines on stdout)
    <exe> --run-ro-build NAME INSTALL OUT
                                     the same for a Ragnarok Online pack (converter ro_conv)
    <exe> --run-unity-build SPEC GAME_ROOT CACHE_DIR
                                     build one Unity game pack (unity.<game>.<scene>) in this process (tools/win_smoke.sh: frozen release gate);
                                     writes <CACHE_DIR>/unity_result.json, exit 0 = pack built
    <exe> --run-ut2004-build SPEC GAME_ROOT CACHE_DIR
                                     build one UT2004 pack (ut2004.<map>[@v2]) incl. the UCC rules export in this process (tools/win_smoke.sh);
                                     writes <CACHE_DIR>/ut2004_result.json, exit 0 = pack built and (Windows) rules exported
    <exe> --run-nfs-music-stream GAME_ROOT CACHE_DIR
                                     build the NFSU2 music pack nfsu2.music.t00 + its PCM16 WAV stream file (what /stream/nfsu2/music/t00.wav serves) and
                                     check the WAV header / size and a ranged read; writes <CACHE_DIR>/nfs_music_stream.json (tools/win_smoke.sh)
    <exe> --selftest                 headless GUI-controller self-test (gui.py --selftest)
    <exe> --update-check             print the update check result (no install)
    <exe> --version                  print the version
    <exe> --diag                     version, install kind, UTF-8 mode, paths (support)
"""
import os, runpy, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # source runs with -I drop the script dir
import runtime                                                       # noqa: E402
from version import VERSION                                          # noqa: E402


def _utf8_streams():
    """-X utf8 semantics for the console output: never crash on a cp1252 console / pipe."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def run_converter(script, args):
    """Run tools/pack.py or tools/modelpack.py from the bundle in-process, as `python -I script args` would."""
    import plugins
    plugins.load_all()
    dirs = [os.path.realpath(d) for d in runtime.converter_dirs()]
    tools = dirs[0]
    path = os.path.realpath(script)
    if os.path.dirname(path) not in dirs or os.path.basename(path) not in runtime.converter_names():
        print(f"--run-converter: only {', '.join(runtime.converter_names())} from {tools} can be run (got {script})",
              file=sys.stderr)
        return 2
    sys.argv = [path] + list(args)
    for d in reversed(dirs):
        sys.path.insert(0, d)
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    return 0


def rose_smoke():
    """Frozen/source smoke check of the vendored ROSE converter (BYOG, lane E): rose_conv imports (all converter modules were bundled),
    VERSION carries the real source hash (VERSION_SOURCE was bundled) and lobby_default.json is there. Returns True when ok."""
    ok = True
    try:
        import rose_conv
        ver = rose_conv.VERSION
        good = bool(ver) and ver != "rv-unknown-1"
        print("  %s rose_conv imports, VERSION %s" % ("ok  " if good else "FAIL", ver))
        ok &= good
        lob = os.path.isfile(rose_conv.LOBBY_DEFAULT)
        print("  %s rose_conv/lobby_default.json bundled" % ("ok  " if lob else "FAIL"))
        ok &= lob
        miss = []
        for name in ("rose_pack", "rose_avatar_pack", "rose_lobby", "rpg1", "rosevfs"):
            try:
                __import__(name)
            except Exception as e:                       # noqa: BLE001
                miss.append("%s (%s)" % (name, e))
        print("  %s converter modules import%s" % ("ok  " if not miss else "FAIL", "" if not miss else ": " + ", ".join(miss)))
        ok &= not miss
    except Exception as e:                               # noqa: BLE001
        print("  FAIL rose_conv import: %r" % (e,))
        ok = False
    ok &= rose_child_smoke()
    return bool(ok)


def rose_child_smoke(timeout=90):
    """One stub ROSE build in a CHILD process (`gsvr-cli --run-rose-build`, as the companion runs the real ones): the
    child entry point starts, reports progress + its result, and the pack lands. Returns True when ok."""
    import shutil, tempfile
    work = tempfile.mkdtemp(prefix="gsvr-rosechild")
    try:
        import rose_conv_stub, rosebuild
        rdir, inst = os.path.join(work, "rose"), os.path.join(work, "inst")
        os.makedirs(rdir)
        os.makedirs(inst)
        with open(os.path.join(inst, "data.idx"), "wb") as fh:
            fh.write(b"idx")
        ups, logs = [], []
        m = rosebuild.Manager(rdir, conv=rose_conv_stub, isolate=True, log=logs.append,
                              on_update=lambda n, f: ups.append(dict(f)), child_env={"GSVR_ROSE_STUB_STEP_S": "0.01"})
        try:
            m.set_install(inst, prebuild=False)
            m.request("birthisland")
            idle = m.wait_idle(timeout)
        finally:
            m.stop()
        good = idle and m.pack_state("birthisland") == "fresh" and bool(ups) and ups[-1].get("state") == "ready" \
            and any(u.get("state") == "building" and u.get("progress", 0) > 0 for u in ups)
        print("  %s ROSE stub build in a child process (%s)" % ("ok  " if good else "FAIL",
                                                                 "ready" if good else "; ".join(logs[-3:]) or "no result"))
        return bool(good)
    except Exception as e:                               # noqa: BLE001
        print("  FAIL ROSE child build: %r" % (e,))
        return False
    finally:
        shutil.rmtree(work, ignore_errors=True)


def unity_smoke():
    """frozen smoke (beta.9: the build shipped without UnityPy and the CloverPit pack failed with 'UnityPy is required'): UnityPy and its native
    texture decoders are bundled and decode one BC1 texture block. In a source run (not frozen) a missing package only warns. Returns True when ok."""
    ok = True
    try:
        import UnityPy                                    # noqa: F401
        import texture2ddecoder, etcpak, astc_encoder, brotli, lz4.block, archspec   # noqa: F401
        px = texture2ddecoder.decode_bc1(bytes.fromhex("ffffffff00000000"), 4, 4)      # one 4x4 BC1 block (white / black, index 0) -> 64 bytes BGRA
        good = len(px) == 64 and px[:3] == b"\xff\xff\xff"
        print("  %s UnityPy %s imports, texture2ddecoder decodes a BC1 block" % ("ok  " if good else "FAIL", getattr(UnityPy, "__version__", "?")))
        ok &= good
        from UnityPy.enums import ClassIDType             # noqa: F401  (enums + resources bundled)
        import fmod_toolkit, PIL.Image, numpy             # noqa: F401  (audio clips / texture export / icon renders)
        from UnityPy.helpers.TypeTreeGenerator import TypeTreeGenerator
        TypeTreeGenerator("6000.2.6f2")                   # native TypeTreeGeneratorAPI loads (DATA / TEXT / FONT of the CloverPit pack)
        import unitygame
        prof = unitygame.load_profile("cloverpit")
        good = bool(prof.get("lever")) and bool(prof.get("extra_textures"))
        print("  %s TypeTreeGeneratorAPI loads, unitygame_profiles/cloverpit.json bundled (%d keys)" % ("ok  " if good else "FAIL", len(prof)))
        ok &= good
    except Exception as e:                                # noqa: BLE001
        if getattr(sys, "frozen", False):
            print("  FAIL UnityPy bundle: %r" % (e,))
            return False
        print("  skip UnityPy (source run, not installed: %r)" % (e,))
    return ok


def modules_smoke():
    """frozen smoke: the module system is bundled and its ed25519 verifier works (RFC 8032 test 1)"""
    try:
        import ed25519, modules
        seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        good = ed25519.verify(ed25519.publickey(seed), b"", ed25519.sign(seed, b"")) and modules.MODULE_API >= 1
        print("  %s modules / ed25519 bundled and working" % ("ok  " if good else "FAIL"))
        return good
    except Exception as e:                               # noqa: BLE001
        print("  FAIL modules import: %r" % (e,))
        return False


def _activate_modules():
    """Game modules (modules.py): off unless enabled in the GUI (gui.json modules_enabled / GSVR_MODULES=1). Runs before companion / gui import
    rosebuild & co, in the GUI, the companion and the --run-rose-build child alike, so all of them see the same module versions.
    Never fatal: on any problem the built-in copies run."""
    try:
        import modules
        modules.activate()
    except Exception:                                    # noqa: BLE001
        pass


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    _utf8_streams()
    _activate_modules()
    cli_default = os.path.basename(sys.executable).lower().startswith("gsvr-cli")
    if argv[:1] == ["--run-converter"]:
        if len(argv) < 2:
            print("usage: --run-converter <script> [args]", file=sys.stderr)
            return 2
        return run_converter(argv[1], argv[2:])
    if argv[:1] == ["--run-rose-build"]:                 # one ROSE pack build in this child process (rosebuild.py)
        import rosebuild
        return rosebuild.child_main(argv[1:])
    if argv[:1] == ["--run-ro-build"]:                   # one Ragnarok Online pack build in this child process (rosebuild.RO)
        import rosebuild
        return rosebuild.child_main(argv[1:], rosebuild.RO)
    if argv[:1] == ["--memcap-child"]:                    # test child of --memcap-test: allocates (and touches) N MB in 64 MB steps
        want, held = int(argv[1]), []
        while sum(len(b) for b in held) < want << 20:
            held.append(bytearray(b"\x01") * (64 << 20))
        print("memcap-child: allocated %d MB without a limit" % want)
        return 0
    if argv[:1] == ["--memcap-test"]:                     # frozen check of the Windows Job Object cap (runtime.limit_child_memory) through the build path
        import buildprog
        cap, alloc = (int(argv[1]) if len(argv) > 1 else 256), (int(argv[2]) if len(argv) > 2 else 1024)
        os.environ["GSVR_CONV_MEM_MB"] = str(cap)
        r = buildprog.run(([runtime.cli_exe()] if runtime.FROZEN else [sys.executable, "-I", os.path.abspath(__file__)]) + ["--memcap-child", str(alloc)], 120)
        tail = (r.stderr.strip().splitlines() or [""])[-1]
        capped = r.returncode != 0 and "allocated" not in r.stdout
        print("[memcap] child allocating %d MB with a %d MB cap: exit %s, %s | %s" % (alloc, cap, r.returncode,
              "STOPPED by the cap" if capped else "NOT STOPPED", tail[:200]))
        return 0 if capped else 1
    if argv[:1] == ["--run-unity-build"]:                # one Unity pack build in this process (the frozen release gate, tools/win_smoke.sh)
        if len(argv) != 4:
            print("usage: --run-unity-build SPEC GAME_ROOT CACHE_DIR", file=sys.stderr)
            return 2
        import json, unitygame
        spec, root, cache = argv[1:]
        os.makedirs(cache, exist_ok=True)
        r = unitygame.CompanionBuilder().build(cache, spec, root, log=lambda m: print(m, flush=True))
        with open(os.path.join(cache, "unity_result.json"), "w", encoding="utf-8") as fh:
            json.dump({"spec": spec, "path": r.get("path"), "size": r.get("size"), "seconds": r.get("seconds"), "cached": r.get("cached")}, fh)
        print("@result " + json.dumps({"size": r.get("size"), "seconds": r.get("seconds")}), flush=True)
        # release gate: the pack must be of the format the spec asked for (fmt=2 -> unity2- cache prefix + header 4; fmt-less -> unity-, header 3)
        want_v2 = unitygame.spec_fmt(spec) == 2
        base = os.path.basename(r.get("path") or "")
        try:
            with open(r["path"], "rb") as fh:
                head = fh.read(16)
        except (OSError, KeyError, TypeError):
            head = b""
        print("@format file=%s want=%s" % (base, "v2" if want_v2 else "v1"), flush=True)
        if not base.startswith("unity2-" if want_v2 else "unity-") or not r.get("size"):
            print("FAIL: pack %r is not the %s format the spec asked for" % (base, "v2" if want_v2 else "v1"), file=sys.stderr)
            return 1
        return 0
    if argv[:1] == ["--run-ut2004-build"]:               # one UT2004 pack build + the UCC rules export (the frozen release gate, tools/win_smoke.sh)
        if len(argv) != 4:
            print("usage: --run-ut2004-build SPEC GAME_ROOT CACHE_DIR", file=sys.stderr)
            return 2
        import json, ut2004, ut2004_ucc
        spec, root, cache = argv[1:]
        os.makedirs(cache, exist_ok=True)
        r = ut2004.PackBuilder().build(cache, spec, root, log=lambda m: print(m, flush=True))
        rules = ut2004.PackBuilder.rules_file(cache, root)
        with open(os.path.join(cache, "ut2004_result.json"), "w", encoding="utf-8") as fh:
            json.dump({"spec": spec, "path": r.get("path"), "size": r.get("size"), "seconds": r.get("seconds"), "rules": bool(rules)}, fh)
        print("@result " + json.dumps({"size": r.get("size"), "seconds": r.get("seconds"), "rules": bool(rules)}), flush=True)
        if not r.get("size") or (ut2004_ucc.supported() and not rules):
            print("FAIL: UT2004 pack or UCC rules export missing (size=%s rules=%s)" % (r.get("size"), bool(rules)), file=sys.stderr)
            return 1
        return 0
    if argv[:1] == ["--run-nfs-music-stream"]:           # NFSU2 music pack -> WAV stream file + ranged read (frozen release gate, tools/win_smoke.sh)
        if len(argv) != 3:
            print("usage: --run-nfs-music-stream GAME_ROOT CACHE_DIR", file=sys.stderr)
            return 2
        import json, struct, nfsu2
        root, cache = argv[1:]
        os.makedirs(cache, exist_ok=True)
        r = nfsu2.PackBuilder().build(cache, "nfsu2.music.t00", root, log=lambda m: print(m, flush=True))
        wav = nfsu2.ensure_music_wav(cache, r["path"], log=lambda m: print(m, flush=True))
        size = os.path.getsize(wav)
        with open(wav, "rb") as fh:
            head = fh.read(44)
            fh.seek(max(44, size // 2)); mid = fh.read(4096)                     # the ranged read a Range: bytes=N- request does
        ok = head[:4] == b"RIFF" and head[8:16] == b"WAVEfmt " and struct.unpack_from("<I", head, 40)[0] == size - 44 and len(mid) == 4096 and size > 1 << 20
        with open(os.path.join(cache, "nfs_music_stream.json"), "w", encoding="utf-8") as fh:
            json.dump({"wav": wav, "size": size, "ok": ok}, fh)
        print("@result " + json.dumps({"size": size, "ok": ok}), flush=True)
        if not ok:
            print("FAIL: music WAV stream file is not a valid PCM16 WAV (size=%d)" % size, file=sys.stderr)
            return 1
        return 0
    if argv[:1] == ["--unity-smoke"]:                    # frozen check: UnityPy + its native decoders are inside the build
        return 0 if unity_smoke() else 1
    if argv[:1] == ["--build-id"]:                       # per-build id of a plug-in build ("" = plain build)
        import plugins
        plugins.load_all()
        print(plugins.first("cli.build_id") or "")
        return 0
    if argv[:1] == ["--plugins"]:                        # which plug-in modules were loaded / skipped (diagnostics)
        import plugins
        plugins.load_all()
        print("loaded:", ", ".join(plugins.LOADED) or "-")
        for n, why in plugins.SKIPPED:
            print("skipped: %s (%s)" % (n, why))
        return 0
    if argv[:1] == ["--version"]:
        print(VERSION)
        return 0
    if argv[:1] == ["--diag"]:
        import updater
        print(f"version {VERSION}  kind {runtime.install_kind()}  platform {updater.platform_key()}  "
              f"python {sys.version.split()[0]}  utf8_mode {sys.flags.utf8_mode}  stdout {sys.stdout.encoding}")
        print(f"install_root {runtime.install_root()}\ntools_dir    {runtime.tools_dir()}\ncompanion    {runtime.companion_argv()}")
        return 0
    if argv[:1] == ["--index-smoke"] and len(argv) > 1:      # win_smoke item `index`: the real installs' index.json must build (never raise)
        import companion
        return companion.index_smoke(argv[1])
    if argv[:1] == ["--service-smoke"] and len(argv) > 1:    # win_smoke item `service`: the REAL service entry (--companion --port N) must start, listen, answer status.json + index.json
        import service_smoke
        return service_smoke.run(argv[1], int(argv[2]) if len(argv) > 2 else 38499)
    if argv[:1] == ["--gtavc-find"]:                         # win_smoke: where the companion itself finds GTA Vice City (same detection; prints the folder, rc 1 = none)
        import gtavc
        f = gtavc.find_installs()
        print(f[0][0] if f else "")
        return 0 if f else 1
    if argv[:1] == ["--gtavc-smoke"] and len(argv) > 3:      # win_smoke item `gtavc` (GTA Vice City installed): city index + one tile2 convert, real service lists the game and serves radio Range = 206
        import gtavc_smoke
        return gtavc_smoke.run(argv[1], argv[2], argv[3], int(argv[4]) if len(argv) > 4 else 38498)
    if argv[:1] == ["--wheel-smoke"] and len(argv) > 1:      # win_smoke item `wheel`: the bundled x64 SDL2.dll loads and the joystick subsystem starts (nothing is opened or sent)
        import wheel_osc
        return wheel_osc.sdl_smoke(argv[1])
    if argv[:1] == ["--rust-pcm-smoke"] and len(argv) > 1:    # win_smoke item `rust_pcm` (beta.26): with GSVR_RUST_PCM=1 the bundled gsvr_pcm library must load and mix byte-identically to the numpy / Python path
        import unitygame
        return unitygame.rust_pcm_smoke(argv[1])
    if argv[:1] == ["--companion"] or (cli_default and argv[:1] not in (["--gui"], ["--selftest"], ["--update-check"], ["--diag"]) and argv[:1] != ["--gui-smoke"] and argv[:1] != ["--index-smoke"] and argv[:1] != ["--service-smoke"] and argv[:1] != ["--gtavc-smoke"]):
        import companion
        return companion.main(argv[1:] if argv[:1] == ["--companion"] else argv)
    if argv[:1] == ["--update-check"]:
        import gui, updater
        c = gui.Controller()
        r = c.check_update()                              # the real path of the GUI: a plug-in's update source first, then the public one
        if r is None:
            print("update check failed:", c.update_error)
            return 1
        print(r["message"])
        if r.get("private"):
            print("private manifest: status=%s version=%s sha256=%s" % (r["status"], r.get("version"), (r.get("sha256") or "")[:16]))
        return 0
    import gui
    if argv[:1] == ["--gui-smoke"] and len(argv) > 1:
        return gui.gui_smoke(argv[1])
    if "--selftest" in argv:
        print("[rose_conv] frozen smoke")
        smoke = rose_smoke() and modules_smoke() and unity_smoke()
        rc = gui.selftest()
        return rc if smoke else (rc or 1)
    gui.run_gui()
    return 0


if __name__ == "__main__":
    # BUGS L-SPAWN (warcraft3 docs/BUGS.md): w3pack bakes models in a 'spawn' process pool on Windows; a frozen
    # worker is this exe started with --multiprocessing-fork, which freeze_support() must catch before main() reads
    # argv (else the worker would start a second companion / GUI). No-op in a normal process.
    import multiprocessing
    multiprocessing.freeze_support()
    sys.exit(main())
