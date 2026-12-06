"""UT2004 gameplay rules for every player: the companion runs the game's OWN UCC.exe (batchexport ... class uc) once, on Windows only, then
tools/ut2004_uc.py turns the exported UnrealScript defaultproperties into the compact rules JSON (numbers only, no script text) that the pack builder
embeds in the UTGP "rules" section.

Safety: the game folder is never written. A work copy of System\\ (.u .dll .ini .int .exe .det .est .u.* only, no Textures) is made in the companion cache; the content folders
(Textures, Sounds, StaticMeshes, Animations, KarmaData, Speech, Music, Maps) are linked read only into the work dir (junction on Windows, symlink elsewhere). The
UnrealScript export and the work dir are deleted afterwards; only the rules JSON stays in the cache (ut2004-rules-<key>.json).
Low priority (runtime.low_priority_kwargs), per package timeout, a failure leaves ut2004-rules-<key>.failed so it is not retried on every build.
Mac / Linux: skipped with a clear message (rules stay absent; the DM runtime shows "no rules").
"""
import hashlib, json, os, shutil, subprocess, sys

import buildprog, runtime

RULES_VER = 2
PACKAGES = ("Core", "Engine", "GamePlay", "UnrealGame", "XEffects", "XGame", "XPickups", "XWeapons")
LINKS = ("Textures", "Sounds", "StaticMeshes", "Animations", "KarmaData", "Speech", "Music", "Maps", "Web")
COPY_EXT = (".u", ".dll", ".ini", ".int", ".exe", ".det", ".est", ".frt", ".itt", ".kot", ".jpt", ".smt", ".chi", ".dat")
SKIP_MSG = "UT2004 rules: skipped (UCC.exe is Windows only) - the deathmatch will start without the original rule numbers"
PKG_TIMEOUT = 600
_skip_logged = False


def supported():
    return sys.platform == "win32"


def _find(system, name):
    try:
        for f in os.listdir(system):
            if f.lower() == name.lower():
                return os.path.join(system, f)
    except OSError:
        pass
    return None


def rules_key(game_root):
    """stat key of the exported script packages (size + mtime) + extraction version + ut2004_uc.py source; None when System\\ lacks them"""
    system = _find(game_root, "System")
    if not system:
        return None
    h = hashlib.sha1(("v%d\n" % RULES_VER).encode())
    for p in PACKAGES:
        f = _find(system, p + ".u")
        if not f:
            return None
        st = os.stat(f)
        h.update(("%s\0%d\0%d\n" % (p.lower(), st.st_size, int(st.st_mtime))).encode())
    try:
        with open(os.path.join(runtime.tools_dir(), "ut2004_uc.py"), "rb") as fh:
            h.update(hashlib.sha256(fh.read()).digest())
    except OSError:
        pass
    return h.hexdigest()[:16]


def rules_path(cache_dir, game_root):
    """existing rules JSON for this install or None (stat only)"""
    k = rules_key(game_root)
    p = os.path.join(cache_dir, "ut2004-rules-%s.json" % k) if k else None
    return p if p and os.path.isfile(p) else None


def rules_tag(path):
    """short content tag for the pack cache key ('' without rules)"""
    if not path:
        return ""
    with open(path, "rb") as fh:
        return "-r" + hashlib.sha1(fh.read()).hexdigest()[:8]


def _link(src, dst):
    if sys.platform == "win32":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", dst, src], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise RuntimeError("junction failed: " + (r.stderr or r.stdout).strip()[:200])
    else:
        os.symlink(src, dst)


def _unlink_all(work, names):
    for n in names:
        p = os.path.join(work, n)
        try:
            os.unlink(p)
        except OSError:
            try:
                os.rmdir(p)
            except OSError:
                pass


def _flatten(raw, out):
    """UCC writes <raw>/<Pkg>/*.uc (a fake / older layout: <raw>/<Pkg>/Classes/*.uc): copy the .uc files to <out>/<Pkg>/ (the layout ut2004_uc.Tree reads)"""
    n = 0
    for dp, _dn, fn in os.walk(raw):
        rel = os.path.relpath(dp, raw).split(os.sep)
        pkg = rel[0]
        for f in fn:
            if f.lower().endswith(".uc") and pkg != ".":
                os.makedirs(os.path.join(out, pkg), exist_ok=True)
                shutil.copyfile(os.path.join(dp, f), os.path.join(out, pkg, f)); n += 1
    return n


def export_rules(game_root, cache_dir, log=print, ucc=None, force=False):
    """-> path of the rules JSON or None (skipped / failed; the reason is logged). ucc = argv prefix of the exporter (tests pass a fake), default <work>\\System\\ucc.exe"""
    os.makedirs(cache_dir, exist_ok=True)
    key = rules_key(game_root)
    if key is None:
        log("ut2004 rules: no System\\*.u script packages found in the install, skipped")
        return None
    final = os.path.join(cache_dir, "ut2004-rules-%s.json" % key)
    failed = final[:-5] + ".failed"
    if os.path.isfile(final):
        return final
    if ucc is None and not supported():
        global _skip_logged
        if not _skip_logged:
            _skip_logged = True
            log(SKIP_MSG)
        return None
    if os.path.isfile(failed) and not force:
        log("ut2004 rules: an earlier export failed (%s), not retrying (delete %s to retry)" % (open(failed, encoding="utf-8").read().strip()[:120], os.path.basename(failed)))
        return None
    system = _find(game_root, "System")
    work = os.path.join(cache_dir, "ut2004-work", "ucc")
    wsys = os.path.join(work, "System")
    raw = os.path.join(work, "raw")
    uc_out = os.path.join(work, "uc")
    linked = []
    try:
        shutil.rmtree(work, ignore_errors=True)
        os.makedirs(wsys)
        os.makedirs(raw)
        for f in os.listdir(system):
            p = os.path.join(system, f)
            fl = f.lower()
            if os.path.isfile(p) and (fl.endswith(COPY_EXT) or ".u." in fl):
                shutil.copyfile(p, os.path.join(wsys, f))
        for n in LINKS:
            src = _find(game_root, n)
            if src and os.path.isdir(src):
                _link(src, os.path.join(work, n)); linked.append(n)
        exe = list(ucc) if ucc else [os.path.join(wsys, "ucc.exe")]
        if not ucc and not os.path.isfile(exe[0]):
            raise RuntimeError("System\\UCC.exe missing")
        log("ut2004 rules: exporting UnrealScript with the game's own UCC.exe (once, low priority)")
        for pkg in PACKAGES:
            os.makedirs(os.path.join(raw, pkg), exist_ok=True)
            argv = exe + ["batchexport", pkg, "class", "uc", os.path.join(raw, pkg)]      # the real UCC.exe writes the .uc files flat into this folder (checked on Windows 2026-12-06)
            r = buildprog.run(argv, PKG_TIMEOUT, cwd=wsys, stdin=subprocess.DEVNULL, **runtime.low_priority_kwargs())
            if r.returncode != 0:
                raise RuntimeError("ucc batchexport %s exit %d" % (pkg, r.returncode))
        if _flatten(raw, uc_out) == 0:
            raise RuntimeError("ucc exported no .uc files")
        tools = runtime.tools_dir()
        if tools not in sys.path:
            sys.path.insert(0, tools)
        import ut2004_uc
        tree = ut2004_uc.Tree(uc_out, refs=True)
        rules = ut2004_uc.dm_rules(tree)
        rules["visual"] = ut2004_uc.visual_rules(tree)
        if not rules.get("weapons") or not any(w.get("modes") and w["modes"][0] for w in rules["weapons"]):
            raise RuntimeError("exported script has no weapon data")
        tmp = final + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(rules, fh, separators=(",", ":"), sort_keys=True)
        os.replace(tmp, final)
        log("ut2004 rules: ready (%d bytes)" % os.path.getsize(final))
        return final
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        msg = str(e) or e.__class__.__name__
        log("ut2004 rules: export failed (%s); the deathmatch will start without the original rule numbers" % msg[:200])
        try:
            with open(failed, "w", encoding="utf-8") as fh:
                fh.write(msg[:300])
        except OSError:
            pass
        return None
    finally:
        _unlink_all(work, linked)
        shutil.rmtree(work, ignore_errors=True)
