#!/usr/bin/env python3
"""Hard-coded AI constants from a local decompile -> the slots `profile_suggest.py` cannot fill from DATA.

The converter only sees serialized fields. Monster speed, sight range, attack range, contact damage and attack
cooldowns are C# literals in methods, so this pass decompiles the player's own `Assembly-CSharp.dll` locally
(`~/.local/bin/ilspy`, the same way the rest of the companion reads the install) and extracts the few numbers the
adapter profile needs. Nothing is uploaded or committed; the decompile is a cache outside the repository and the
result only carries class names, numbers and line numbers (no decompiled text).

The patterns are deliberately small and explainable, not a C# parser:

  * `agent.speed = 6f` and `agent.speed = Mathf.Clamp(..., 3f, 12f)` (state 0 = roam, max = chase)
  * `CheckLineOfSightForPlayer(...)`, `GetAllPlayersInLineOfSight(...)`, other `CheckLineOfSight*` / `HasLineOfSight*`
  * `DamagePlayer(30, ...)` / `KillPlayer(...)` (instant kill) and `Vector3.Distance(...) < 2f` near an attack
  * `timeSinceHittingPlayer < 0.5f`, `attackCooldown = ...`, `WaitForSeconds(0.65f)` in a kill animation

`--profile` reads a JSON written by `profile_suggest.py`, joins its enemy rows to the extracted classes and puts the
values in `kit.enemies.code`; the four code-only enemy slots (`speed`, `sight_range`, `attack_range`, `damage`) are
removed from `suggest.missing` when every joined class has them. `--brief` prints a one-line-per-monster check.

  python3 -I code_constants.py --dll <Assembly-CSharp.dll> --profile profile.json --out profile_with_code.json --brief
  python3 -I code_constants.py --src <decompiled dir or .cs> --classes A,B --brief
"""
import argparse
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REV = "cc-1"
DEFAULT_ILSPY = "~/.local/bin/ilspy"
CODE_SLOTS = ("speed", "sight_range", "attack_range", "damage")
VALUE_SLOTS = CODE_SLOTS + ("chase_speed", "attack_cooldown")

# name fragments that mark a "time since ..." guard for the next hit
_HIT_NAMES = ("timesincehitting", "timesincehit", "hittingtimer", "hittimer", "hitcooldown", "attackcooldown",
              "damagecooldown", "attackdelay", "hitdelay", "cooldown")
_TIMER_NAMES = ("timer", "meter", "interval", "duration", "delay", "cooldown", "time")
_ATTACK_METHODS = ("oncollidewithplayer", "oncollide", "attack", "hit", "kill", "damage")

_NUM = r"-?\d+(?:\.\d+)?"
_CLASS_RE = re.compile(r"\b(?:class|struct)\s+([A-Za-z_]\w*)")
_METHOD_RE = re.compile(
    r"(?m)^[ \t]*(?:(?:public|private|protected|internal|static|virtual|override|sealed|async|extern|unsafe|new|partial|abstract)\s+)+"
    r"[A-Za-z_][\w<>\[\],\.\?]*\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:where[^{]+)?\{")
_SPEED_RE = re.compile(r"\b([A-Za-z_]\w*)\.speed\s*=\s*([^;]+);")
_LOS_RE = re.compile(
    r"\b(CheckLineOfSightForPlayer|CheckLineOfSightForItem|CheckLineOfSightForPosition|"
    r"GetAllPlayersInLineOfSightNonAlloc|GetAllPlayersInLineOfSight|CheckLineOfSight|HasLineOfSightToPosition)\s*\(")
_DAMAGE_RE = re.compile(r"\bDamagePlayer\s*\(")
_KILL_RE = re.compile(r"\bKillPlayer\s*\(")
_WAIT_RE = re.compile(r"\bWaitForSeconds\s*\(\s*(" + _NUM + r")f?\s*\)")
_ASSIGN_RE = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*(" + _NUM + r")f?\s*;")
_COMPARE_RE = re.compile(r"\b([A-Za-z_]\w*)\s*(<|>|<=|>=)\s*(" + _NUM + r")f?\b")
_RANGE_FIELD_RE = re.compile(r"\b([A-Za-z_]\w*(?:range|distance|radius)[A-Za-z_]*|[A-Za-z_]\w*)\s*=\s*(" + _NUM + r")f?\s*;",
                             re.IGNORECASE)
_RANGE_GUARD_RE = re.compile(r"Vector3\.Distance\s*\([^;]*?\)\s*<\s*(" + _NUM + r")f?")


# ---------------------------------------------------------------------------------------------------------------------
# source masking / tiny structural helpers (no C# parser, just enough to not read comments or strings)
# ---------------------------------------------------------------------------------------------------------------------
def mask_source(s):
    """blank out comments, string and char literals (newlines kept, so offsets and line numbers still line up)."""
    out = list(s)
    i, n = 0, len(s)
    while i < n:
        if s.startswith("//", i):
            j = s.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            j = n if j < 0 else j + 2
            for k in range(i, j):
                if out[k] not in "\r\n":
                    out[k] = " "
            i = j
        elif s[i] == '"' or (s[i] in "@$" and i + 1 < n and s[i + 1] in '@$"'):
            q = i
            while q < n and s[q] in "@$":
                q += 1
            if q >= n or s[q] != '"':
                i += 1
                continue
            verbatim = "@" in s[i:q]
            if s.startswith('"""', q):
                end = s.find('"""', q + 3)
                j = n if end < 0 else end + 3
            else:
                j = q + 1
                while j < n:
                    if verbatim and s[j] == '"':
                        if j + 1 < n and s[j + 1] == '"':
                            j += 2
                            continue
                        j += 1
                        break
                    if not verbatim and s[j] == "\\":
                        j += 2
                        continue
                    if not verbatim and s[j] == '"':
                        j += 1
                        break
                    j += 1
            for k in range(i, j):
                if out[k] not in "\r\n":
                    out[k] = " "
            i = j
        elif s[i] == "'":
            j = i + 1
            while j < n:
                if s[j] == "\\":
                    j += 2
                    continue
                if s[j] == "'":
                    j += 1
                    break
                j += 1
            for k in range(i, j):
                if out[k] not in "\r\n":
                    out[k] = " "
            i = j
        else:
            i += 1
    return "".join(out)


def _brace_end(masked, open_at):
    """index just after the matching '}' (masked text has no braces in comments/strings)."""
    depth = 0
    for i in range(open_at, len(masked)):
        if masked[i] == "{":
            depth += 1
        elif masked[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(masked)


def _split_args(masked, open_at):
    """top-level arguments of a call whose '(' is at open_at (does not include the parentheses)."""
    depth, start, out = 1, open_at + 1, []
    for i in range(open_at + 1, len(masked)):
        c = masked[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                out.append(masked[start:i])
                return out
        elif c == "," and depth == 1:
            out.append(masked[start:i])
            start = i + 1
    return out


def _line(text, pos):
    return text.count("\n", 0, max(0, pos)) + 1


def _num(s):
    m = re.fullmatch(r"\s*(" + _NUM + r")[fFdDmM]?\s*", s or "")
    return float(m.group(1)) if m else None


def _first_num(s):
    m = re.search(r"(?<![\w.])(" + _NUM + r")[fFdDmM]?(?![\w.])", s or "")
    return float(m.group(1)) if m else None


def _methods(masked, start, end):
    """[(name, body_start, body_end)] of methods inside a class body (best effort, enough for method context)."""
    out = []
    for m in _METHOD_RE.finditer(masked, start, end):
        brace = masked.find("{", m.end() - 1)
        if brace < 0 or brace >= end:
            continue
        out.append((m.group(1), brace, min(_brace_end(masked, brace), end)))
    return out


def _state_blocks(masked, start, end):
    """source ranges of 'state 0' (roam): switch cases and `if (currentBehaviourStateIndex == 0)` blocks."""
    out = []
    for sw in re.finditer(r"\bswitch\s*\(\s*currentBehaviourStateIndex\s*\)", masked[start:end]):
        sw_at = start + sw.start()
        brace = masked.find("{", sw.end())
        if brace < 0 or brace >= end:
            continue
        sw_end = min(_brace_end(masked, brace), end)
        for state in (0, 1, 2):
            for case in re.finditer(r"\bcase\s+%d\s*:" % state, masked[brace:sw_end]):
                case_at = brace + case.start()
                nxt = re.search(r"(?m)^\s*(?:case\s+-?\d+\s*:|default\s*:)", masked[brace + case.end():sw_end])
                case_end = brace + case.end() + nxt.start() if nxt else sw_end
                out.append((case_at, case_end, "case %d" % state))
    for cond in re.finditer(r"\bcurrentBehaviourStateIndex\s*==\s*0\b", masked[start:end]):
        brace = masked.find("{", start + cond.end())
        if 0 <= brace < end:
            out.append((start + cond.start(), min(_brace_end(masked, brace), end), "if state 0"))
    return out


def _state_at(pos, blocks):
    best = None
    for a, b, label in blocks:
        if a <= pos < b:
            if best is None or (b - a) < (best[1] - best[0]):
                best = (a, b, label)
    return best[2] if best else None


def _method_at(pos, methods):
    best = None
    for name, a, b in methods:
        if a <= pos < b:
            if best is None or (b - a) < (best[2] - best[1]):
                best = (name, a, b)
    return best[0] if best else ""


def _method_span(pos, methods):
    for name, a, b in methods:
        if a <= pos < b:
            return name, a, b
    return "", -1, -1


# ---------------------------------------------------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------------------------------------------------
def _speed_values(masked, start, end, methods, states):
    out = []
    for m in _SPEED_RE.finditer(masked, start, end):
        expr = m.group(2)
        pos = m.start()
        value = _num(expr)
        lo = hi = None
        if value is None:
            cm = re.match(r"\s*Mathf\.Clamp\s*\(", expr)
            if cm:
                args = _split_args(expr, expr.find("("))
                if len(args) >= 3:
                    lo, hi = _num(args[-2]), _num(args[-1])
        out.append(dict(value=value, min=lo, max=hi, pos=pos, line=_line(masked, pos),
                        method=_method_at(pos, methods), state=_state_at(pos, states),
                        field=m.group(1)))
    return out


def _pick_speed(speeds):
    """roam speed: positive state-0 value (max if a branch has several); fallback: a sane non-zero literal."""
    roam = [s for s in speeds if s["state"] in ("case 0", "if state 0") and (s["value"] or 0) > 0]
    if roam:
        best = max(roam, key=lambda s: (s["value"], -s["line"]))
        return best["value"], best
    sane = [s for s in speeds if (s["value"] or 0) > 0 and s["value"] <= 100
            and "stun" not in s["method"].lower() and "dead" not in s["method"].lower()]
    if sane:
        best = sane[0]
        return best["value"], best
    return None, None


def _sight_values(masked, start, end, methods):
    out = []
    for m in _LOS_RE.finditer(masked, start, end):
        fn = m.group(1)
        args = _split_args(masked, m.end() - 1)
        idx = 1 if fn in ("CheckLineOfSightForItem", "CheckLineOfSightForPosition", "CheckLineOfSight",
                          "HasLineOfSightToPosition") else 0
        value = _first_num(args[idx]) if len(args) > idx else None
        if value is None and args:
            value = _first_num(args[0])
        player_call = fn in ("CheckLineOfSightForPlayer", "GetAllPlayersInLineOfSightNonAlloc", "GetAllPlayersInLineOfSight")
        kind = "player" if player_call else ("observed" if fn == "HasLineOfSightToPosition" else "sight")
        pos = m.start()
        out.append(dict(value=value, kind=kind, call=fn, line=_line(masked, pos), pos=pos,
                        method=_method_at(pos, methods), state=_state_at(pos, _state_blocks(masked, start, end))))
    return out


def _pick_sight(sights):
    """first player-perception call (the trigger sight), then any monster sight, then the observed/stalk range."""
    for kind in ("player", "sight", "observed"):
        for s in sights:
            if s["kind"] == kind and s["value"] is not None:
                return s["value"], s
    return None, None


def _damage_values(masked, start, end, methods):
    dmg, kill = [], []
    for m in _DAMAGE_RE.finditer(masked, start, end):
        args = _split_args(masked, m.end() - 1)
        value = _first_num(args[0]) if args else None
        pos = m.start()
        if value is not None:
            dmg.append(dict(value=value, line=_line(masked, pos), pos=pos, method=_method_at(pos, methods)))
    for m in _KILL_RE.finditer(masked, start, end):
        pos = m.start()
        kill.append(dict(line=_line(masked, pos), pos=pos, method=_method_at(pos, methods)))
    return dmg, kill


def _attack_range(masked, start, end, methods, dmg, kill):
    """named range constant, else the `< distance` guard in the attacking method, else contact (0.0)."""
    named = []
    for m in _RANGE_FIELD_RE.finditer(masked, start, end):
        name = m.group(1)
        if re.search(r"(attack|melee|hit|damage).*(range|distance|radius)|(range|distance|radius).*(attack|melee|hit|damage)",
                     name, re.IGNORECASE):
            named.append(float(m.group(2)))
    if named:
        return min(named), "named", None
    for hit in dmg + kill:
        name, a, b = _method_span(hit["pos"], methods)
        if a < 0:
            continue
        gm = _RANGE_GUARD_RE.search(masked, a, b)
        if gm:
            return float(gm.group(1)), "distance_guard", name
    contact = any("oncollide" in (m[0] or "").lower() or "meetsstandardplayercollision" in masked[m[1]:m[2]].lower()
                  for m in methods)
    if contact or dmg or kill:
        return 0.0, "contact" if contact else "unknown", None
    return None, "unknown", None


def _cooldown(masked, start, end, methods, dmg, kill):
    guards = []
    for m in _COMPARE_RE.finditer(masked, start, end):
        name, op, value = m.group(1), m.group(2), float(m.group(3))
        low = name.lower()
        if op == "<" and value > 0 and any(h in low for h in _HIT_NAMES):
            pos = m.start()
            guards.append(dict(value=value, line=_line(masked, pos), method=_method_at(pos, methods), field=name))
    if guards:
        best = min(guards, key=lambda g: (g["line"], g["value"]))
        return best["value"], "hit_guard", best
    assigned = []
    for m in _ASSIGN_RE.finditer(masked, start, end):
        name, value = m.group(1), float(m.group(2))
        if value > 0 and any(h in name.lower() for h in _HIT_NAMES):
            pos = m.start()
            assigned.append(dict(value=value, line=_line(masked, pos), method=_method_at(pos, methods), field=name))
    if assigned:
        best = min(assigned, key=lambda g: (g["line"], g["value"]))
        return best["value"], "cooldown_field", best
    # a kill/attack routine that waits: the neck-snap / bite animation is the attack cooldown
    waits = []
    for m in _WAIT_RE.finditer(masked, start, end):
        pos = m.start()
        method = _method_at(pos, methods)
        if any(t in method.lower() for t in _ATTACK_METHODS):
            waits.append(dict(value=float(m.group(1)), line=_line(masked, pos), method=method))
    if waits:
        best = waits[0]
        return best["value"], "wait_animation", best
    return None, None, None


def _timers(masked, start, end, methods):
    """named non-zero state timers (angry timer, give-up timer, ...) as extra evidence, not profile slots."""
    out = {}
    for m in _ASSIGN_RE.finditer(masked, start, end):
        name, value = m.group(1), float(m.group(2))
        if value <= 0 or not any(t in name.lower() for t in _TIMER_NAMES):
            continue
        pos = m.start()
        out.setdefault(name, []).append(dict(value=value, line=_line(masked, pos), method=_method_at(pos, methods)))
    for m in _COMPARE_RE.finditer(masked, start, end):
        name, value = m.group(1), float(m.group(3))
        if value <= 0 or not any(t in name.lower() for t in _TIMER_NAMES):
            continue
        pos = m.start()
        out.setdefault(name + " (threshold)", []).append(dict(value=value, line=_line(masked, pos),
                                                              method=_method_at(pos, methods)))
    return out


def extract_class(masked, text, start, end, file_name=""):
    methods = _methods(masked, start, end)
    states = _state_blocks(masked, start, end)
    speeds = _speed_values(masked, start, end, methods, states)
    speed, speed_ev = _pick_speed(speeds)
    chase = [s["value"] for s in speeds if (s["value"] or 0) > 0]
    chase += [s["max"] for s in speeds if (s["max"] or 0) > 0]
    sights = _sight_values(masked, start, end, methods)
    sight, sight_ev = _pick_sight(sights)
    dmg, kill = _damage_values(masked, start, end, methods)
    if dmg:
        damage, damage_kind = max(d["value"] for d in dmg), "damage"
        damage_ev = max(dmg, key=lambda d: d["value"])
    elif kill:
        damage, damage_kind = "instant_kill", "instant_kill"
        damage_ev = kill[0]
    else:
        damage = damage_kind = damage_ev = None
    attack_range, attack_kind, attack_method = _attack_range(masked, start, end, methods, dmg, kill)
    cooldown, cooldown_kind, cooldown_ev = _cooldown(masked, start, end, methods, dmg, kill)
    values = {}
    if speed is not None:
        values["speed"] = speed
    if chase:
        values["chase_speed"] = max(chase)
    if sight is not None:
        values["sight_range"] = sight
    if attack_range is not None:
        values["attack_range"] = attack_range
    if damage is not None:
        values["damage"] = damage
    if cooldown is not None:
        values["attack_cooldown"] = cooldown
    evidence = dict(
        speed=[dict(value=s["value"], min=s["min"], max=s["max"], line=s["line"], method=s["method"], state=s["state"])
               for s in speeds],
        sight=[dict(value=s["value"], kind=s["kind"], call=s["call"], line=s["line"], method=s["method"]) for s in sights],
        damage=[dict(value=d["value"], line=d["line"], method=d["method"]) for d in dmg],
        kill=[dict(line=k["line"], method=k["method"]) for k in kill],
        cooldown=dict(value=cooldown, kind=cooldown_kind),
    )
    if speed_ev:
        evidence["speed_chosen"] = dict(value=speed_ev["value"], line=speed_ev["line"], method=speed_ev["method"],
                                        state=speed_ev["state"])
    if sight_ev:
        evidence["sight_chosen"] = dict(value=sight_ev["value"], call=sight_ev["call"], kind=sight_ev["kind"],
                                        line=sight_ev["line"], method=sight_ev["method"])
    if damage_ev:
        evidence["damage_chosen"] = dict(kind=damage_kind, line=damage_ev["line"], method=damage_ev["method"])
    if attack_method:
        evidence["attack_method"] = attack_method
    return dict(values=values, evidence=evidence, timers=_timers(masked, start, end, methods),
                attack_kind=attack_kind, file=file_name, line=_line(text, start))


def parse_source(path, only=None):
    """one .cs file -> {class name: extracted values} (only = optional set of class names)."""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    masked = mask_source(text)
    spans = []
    for m in _CLASS_RE.finditer(masked):
        brace = masked.find("{", m.end())
        if brace < 0 or ";" in masked[m.end():brace]:
            continue
        spans.append((m.group(1), m.start(), brace, _brace_end(masked, brace)))
    out = {}
    for name, _decl, brace, end in spans:
        if only and name not in only:
            continue
        own = masked
        nested = [s for s in spans if s[2] > brace and s[3] <= end and s[2] != brace]
        if nested:                                          # a nested helper class must not leak its methods into the outer class
            buf = list(masked)
            for _n, _d, b, e in nested:
                for k in range(b, e):
                    if buf[k] not in "\r\n":
                        buf[k] = " "
            own = "".join(buf)
        r = extract_class(own, text, brace, end, os.path.basename(path))
        if not r["values"]:
            continue
        if name in out:                                     # partial class / same type in two files: keep the fuller one
            if len(r["values"]) <= len(out[name]["values"]):
                continue
        out[name] = r
    return out


def iter_cs(path):
    if os.path.isfile(path):
        yield path
        return
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in ("obj", "bin", ".git"))
        for f in sorted(files):
            if f.endswith(".cs"):
                yield os.path.join(root, f)


def extract(paths, only=None):
    classes = {}
    nfiles = 0
    for p in paths:
        for f in iter_cs(p):
            nfiles += 1
            got = parse_source(f, only)
            for name, r in got.items():
                old = classes.get(name)
                if old is None or len(r["values"]) > len(old["values"]):
                    classes[name] = r
    return dict(rev=REV, classes={k: classes[k] for k in sorted(classes)},
                source=dict(kind="src", files=nfiles, classes=len(classes)))


# ---------------------------------------------------------------------------------------------------------------------
# local ILSpy
# ---------------------------------------------------------------------------------------------------------------------
def find_ilspy(explicit=""):
    for p in (explicit, os.environ.get("CODE_CONSTANTS_ILSPY", ""), DEFAULT_ILSPY):
        if p:
            p = os.path.expanduser(p)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    w = shutil.which("ilspy")
    if w:
        return w
    raise FileNotFoundError("ilspy not found (expected %s; pass --ilspy)" % DEFAULT_ILSPY)


def decompile(dll, workdir, ilspy="", force=False, log=None):
    """run the local ilspy wrapper once; the .cs cache and a stamp live outside the repo."""
    dll = os.path.abspath(os.path.expanduser(dll))
    workdir = os.path.abspath(os.path.expanduser(workdir))
    if not os.path.isfile(dll):
        raise FileNotFoundError("assembly not found: %s" % dll)
    exe = find_ilspy(ilspy)
    st = os.stat(dll)
    stamp = os.path.join(workdir, ".code_constants.stamp")
    want = "%s\n%d\n%d\n" % (dll, st.st_size, int(st.st_mtime))
    if not force and os.path.isfile(stamp):
        try:
            have = open(stamp, "r", encoding="utf-8").read()
        except OSError:
            have = ""
        if have == want and any(f.endswith(".cs") for f in os.listdir(workdir)):
            return workdir, exe
    os.makedirs(workdir, exist_ok=True)
    cmd = [exe, "-p", "-o", workdir, dll]
    if log:
        log("code_constants: decompiling %s -> %s" % (os.path.basename(dll), workdir))
    subprocess.run(cmd, check=True)
    with open(stamp, "w", encoding="utf-8") as fh:
        fh.write(want)
    return workdir, exe


def extract_dll(dll, workdir="", ilspy="", only=None, force=False, log=None):
    workdir = workdir or os.path.join(tempfile.gettempdir(), "gsvr_code_constants",
                                      hashlib.sha1(os.path.abspath(os.path.expanduser(dll)).encode()).hexdigest()[:12])
    src, exe = decompile(dll, workdir, ilspy, force, log)
    res = extract([src], only)
    res["source"].update(kind="dll", ilspy=os.path.basename(exe), workdir=src)
    return res


# ---------------------------------------------------------------------------------------------------------------------
# feed profile_suggest.py
# ---------------------------------------------------------------------------------------------------------------------
def apply_to_profile(result, extracted):
    """profile_suggest result + code constants -> copy with per-enemy `code` rows and the code slots not missing.

    Only enemy rows that have a join to an extracted class get values. A missing slot is cleared only when every
    such joined row has a value for it, so a half-covered slot stays visible instead of pretending to be complete.
    """
    out = copy.deepcopy(result)
    classes = extracted.get("classes", {})
    ent = out.setdefault("kit", {}).setdefault("enemies", {})
    joins = out.get("suggest", {}).get("joins", [])
    rows = {}
    for j in joins:
        cls = j.get("class_")
        if cls in classes:
            rows[j.get("row") or cls] = dict({"class": cls}, **classes[cls]["values"])
    if not rows:                                            # no join hints: keep the class names themselves
        for cls, info in classes.items():
            rows[cls] = dict({"class": cls}, **info["values"])
    if rows:
        ent["code"] = rows
    sug = out.setdefault("suggest", {})
    src = extracted.get("source", {})
    sug["code"] = dict(rev=extracted.get("rev"), classes=sorted(classes), rows=sorted(rows),
                       slots=sorted({s for r in rows.values() for s in r if s != "class"}),
                       source={k: v for k, v in src.items() if k in ("kind", "files", "classes", "ilspy")},
                       values={r: {k: v for k, v in d.items() if k != "class"} for r, d in rows.items()})
    missing = sug.setdefault("missing", {})
    slots = missing.get("enemies", [])
    filled = [s for s in slots if rows and all(s in r and r[s] is not None for r in rows.values())]
    missing["enemies"] = [s for s in slots if s not in filled]
    sug["code"]["filled"] = filled
    return out


def brief(extracted, filled=()):
    lines = []
    for name, r in extracted.get("classes", {}).items():
        v = r["values"]
        bits = ["%s=%s" % (k, v[k]) for k in VALUE_SLOTS if k in v]
        bits.append("attack=%s" % r.get("attack_kind", "?"))
        lines.append("%-28s %s (%s:%d)" % (name, " ".join(bits), r.get("file", "?"), r.get("line", 0)))
    if filled:
        lines.append("profile missing slots filled from code: %s" % ", ".join(filled))
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dll", help="player's Assembly-CSharp.dll (decompiled with the local ILSpy)")
    g.add_argument("--src", action="append", default=[], help="already decompiled .cs file or directory (repeatable)")
    ap.add_argument("--workdir", default="", help="ilspy output cache (default: temp dir, never the repo)")
    ap.add_argument("--ilspy", default="", help="ILSpy executable (default: %s)" % DEFAULT_ILSPY)
    ap.add_argument("--classes", default="", help="only these class names, comma separated")
    ap.add_argument("--profile", default="", help="profile_suggest.py JSON to fill")
    ap.add_argument("--out", default="", help="write JSON here (profile is written too when --profile is used)")
    ap.add_argument("--force", action="store_true", help="decompile again even if the cache stamp matches")
    ap.add_argument("--brief", action="store_true", help="one line per class instead of JSON")
    a = ap.parse_args(argv)
    only = {c.strip() for c in a.classes.split(",") if c.strip()} or None
    profile = None
    if a.profile:
        with open(a.profile, "r", encoding="utf-8") as fh:
            profile = json.load(fh)
        if only is None:
            only = {j.get("class_") for j in profile.get("suggest", {}).get("joins", []) if j.get("class_")} or None
    if a.dll:
        res = extract_dll(a.dll, a.workdir, a.ilspy, only, a.force, log=lambda m: print(m, file=sys.stderr))
    else:
        res = extract(a.src, only)
    ext = res
    filled = []
    if profile is not None:
        res = apply_to_profile(profile, res)
        filled = res.get("suggest", {}).get("code", {}).get("filled", [])
    text = json.dumps(res, indent=1, sort_keys=True) + "\n"
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        tmp = a.out + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, a.out)
    if a.brief:
        print(brief(ext, filled))
    elif not a.out:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
