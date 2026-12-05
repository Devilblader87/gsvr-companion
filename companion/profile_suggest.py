"""Automatic adapter-profile suggester: converted Unity DATA -> proposed `kit` profile (field -> kit-slot mappings).

Input is what the converter already writes: a pack with a DATA section (`*.gup`), `dataobjects.json`
(`unitygame.py dataobjects`) or a decoded dict (`unitygame.decode_data_section`). Output is a profile JSON in the
shape of the kit design (section "Adapter profile"): `kit.<role>.fields.<slot> = "<field path>"`, plus a `suggest` block
with a confidence (0..1) and the reasons per mapping, the runner-up candidates and the slots that could NOT be found.

The suggestion is only a proposal: a second reader (DeepSeek, `review_brief`) checks the low-confidence rows, and the
profile author owns the result. Nothing here knows a game by name: roles and slots are found by field/class NAME tokens
(camelCase split + synonyms), TYPE (int/float/bool/string) and VALUE RANGE heuristics only. Field values are read to
score candidates and are never written to the output (only min/max ranges of the winning field, no per-object data).

  python3 -I profile_suggest.py <pack.gup | dataobjects.json> [more inputs] [--out profile.json] [--min-conf 0.45] [--brief]
"""
import difflib
import json
import os
import re
import sys

REV = "psug-1"

# ---------------------------------------------------------------------------------------------------------------------
# slot catalogue. role -> class-name hints, per slot: synonym token sets (any set fully present = strong), expected type,
# plausible value predicate, optional must / forbid tokens. Tokens are lower-case word stems (see _stem).
# ---------------------------------------------------------------------------------------------------------------------
ROLE_HINTS = {
    "items":   ("item", "scrap", "loot", "pickup", "prop", "grabbable", "goods", "inventory"),
    "enemies": ("enemy", "monster", "creature", "mob", "npc", "ai", "hostile", "foe"),
    "quota":   ("quota", "deadline", "profit", "goal", "target", "objective"),
    "phase":   ("time", "day", "clock", "hour", "daytime", "cycle"),
    "levels":  ("level", "moon", "planet", "map", "stage", "zone", "world", "mission"),
    "player":  ("player", "controller", "character", "pawn", "hero"),
}
TABLE_ROLES = ("items", "enemies", "levels")           # one row per object (or per class family)

# (synonym token sets, type, range predicate name, must tokens, forbid tokens)
SLOTS = {
    "items": {
        "name":        ([("name",), ("item", "name"), ("display", "name"), ("title",)], "str", None, (), ()),
        "id":          ([("id",), ("item", "id"), ("index",), ("key",)], "int", "unique", (), ()),
        "weight":      ([("weight",), ("mass",), ("burden",)], "float", "weight", (), ()),
        "value_min":   ([("min", "value"), ("min", "worth"), ("min", "price"), ("min", "cost")], "int", "money", ("min",), ("max",)),
        "value_max":   ([("max", "value"), ("max", "worth"), ("max", "price"), ("max", "cost")], "int", "money", ("max",), ("min",)),
        "price":       ([("credits", "worth"), ("price",), ("cost",), ("buy", "price")], "int", "money", (), ("min", "max")),
        "two_hand":    ([("two", "hand"), ("both", "hands"), ("heavy",)], "bool", None, (), ("animation", "anim")),
        "is_scrap":    ([("is", "scrap"), ("scrap",), ("sellable",), ("loot",)], "bool", None, (), ()),
        "battery_use": ([("battery", "usage"), ("battery", "use"), ("power", "usage"), ("drain",)], "float", "positive", (), ()),
        "conductive":  ([("conductive", "metal"), ("conductive",), ("metal",)], "bool", None, (), ()),
    },
    "enemies": {
        "name":        ([("enemy", "name"), ("name",), ("display", "name"), ("title",)], "str", None, (), ()),
        "hp":          ([("enemy", "hp"), ("hp",), ("health",), ("hit", "points"), ("life",)], "int", "hp", (), ("max", "multiplier")),
        "power":       ([("power", "level"), ("threat",), ("cost",), ("power",)], "float", "small", (), ("diversity", "max")),
        "max_count":   ([("max", "count"), ("max", "spawn"), ("limit",)], "int", "small", ("max",), ()),
        "stun_mult":   ([("stun", "time", "multiplier"), ("stun", "multiplier"), ("stun",)], "float", "positive", ("stun",), ("difficulty", "can", "sfx", "timer", "normalized")),
        "door_speed":  ([("door", "speed", "multiplier"), ("door", "speed"), ("door",)], "float", "positive", ("door",), ()),
        "outside":     ([("is", "outside", "enemy"), ("outside",), ("outdoor",)], "bool", None, ("outside",), ()),
        "daytime":     ([("is", "daytime", "enemy"), ("daytime",), ("day", "only")], "bool", None, (), ()),
        "group_size":  ([("spawn", "group"), ("group", "size"), ("group",)], "int", "small", ("group",), ()),
        "speed":       ([("move", "speed"), ("walk", "speed"), ("run", "speed"), ("speed",)], "float", "speed", ("speed",), ("door", "multiplier", "movement", "sync")),
        "sight_range": ([("sight", "range"), ("view", "distance"), ("vision",), ("sight",), ("see", "distance")], "float", "positive", (), ()),
        "attack_range": ([("attack", "range"), ("attack", "distance"), ("reach",)], "float", "positive", (), ()),
        "damage":      ([("damage",), ("dmg",), ("attack", "power")], "int", "positive", ("damage",), ("sfx", "audio")),
    },
    "quota": {
        "start_quota":   ([("starting", "quota"), ("start", "quota"), ("initial", "quota"), ("first", "quota")], "int", "money", ("quota",), ()),
        "deadline_days": ([("deadline", "days", "amount"), ("deadline", "days"), ("days", "per", "quota"), ("deadline",)], "int", "days", ("deadline",), ()),
        "steepness":     ([("increase", "steepness"), ("steepness",), ("exponent",), ("growth",)], "float", "positive", ("steep",), ()),
        "base_increase": ([("base", "increase"), ("quota", "increase"), ("increase",)], "float", "money", ("increase",), ("steep",)),
        "rand_mult":     ([("randomizer", "multiplier"), ("random", "multiplier"), ("random", "factor")], "float", "positive", ("random",), ()),
        "start_credits": ([("starting", "credits"), ("start", "credits"), ("starting", "money"), ("starting", "cash")], "int", "money", ("credits",), ()),
    },
    "phase": {
        "hour_len":    ([("length", "hours"), ("hour", "length"), ("seconds", "per", "hour")], "float", "positive", ("hour",), ("number", "num", "count")),
        "hours":       ([("number", "hours"), ("hours", "per", "day"), ("hour", "count"), ("num", "hours")], "int", "days", ("hour",), ("length",)),
        "speed_mult":  ([("time", "speed", "multiplier"), ("time", "scale"), ("global", "time", "speed"), ("speed", "multiplier")], "float", "positive", ("speed",), ("weather", "door", "level")),
        "leave_time":  ([("leave", "automatically", "time"), ("ship", "leave"), ("auto", "leave"), ("day", "end")], "float", "unit", ("leave",), ()),
    },
    "levels": {
        "name":        ([("planet", "name"), ("level", "name"), ("moon", "name"), ("scene", "name"), ("name",)], "str", None, (), ()),
        "id":          ([("level", "id"), ("id",), ("index",)], "int", "unique", (), ()),
        "min_scrap":   ([("min", "scrap"), ("min", "loot"), ("min", "items")], "int", "small", ("min",), ("total", "value")),
        "max_scrap":   ([("max", "scrap"), ("max", "loot"), ("max", "items")], "int", "small", ("max",), ("total", "value")),
        "max_power":   ([("max", "enemy", "power", "count"), ("max", "enemy", "power"), ("max", "power")], "int", "small", ("power",), ("outside", "daytime", "diversity")),
        "day_speed":   ([("day", "speed", "multiplier"), ("day", "speed")], "float", "positive", ("speed",), ()),
    },
    "player": {
        "move_speed":  ([("movement", "speed"), ("move", "speed"), ("walk", "speed")], "float", "speed", ("speed",), ("climb", "slip", "insanity", "drunk", "poison", "slope")),
        "sprint_time": ([("sprint", "time"), ("stamina",), ("sprint", "duration")], "float", "positive", ("sprint",), ()),
        "jump_force":  ([("jump", "force"), ("jump", "height"), ("jump",)], "float", "positive", ("jump",), ()),
        "health":      ([("health",), ("hp",), ("max", "health")], "int", "hp", (), ("regenerate", "timer", "critical")),
        "grab_range":  ([("grab", "distance"), ("grab", "range"), ("interact", "distance"), ("reach",)], "float", "positive", (), ()),
    },
}

# arrays of structs that carry a weight next to a reference: spawn tables ("rarity", "weight", "chance")
WEIGHT_NAMES = ("rarity", "weight", "chance", "probability", "frequency")
LIST_KINDS = (("scrap", "scrap_spawns"), ("loot", "scrap_spawns"), ("item", "scrap_spawns"), ("outside", "outside_enemy_spawns"),
              ("daytime", "daytime_enemy_spawns"), ("enemies", "enemy_spawns"), ("enemy", "enemy_spawns"), ("monster", "enemy_spawns"))

_SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
_STEM = {"hands": "hand", "handed": "hand", "groups": "group", "hours": "hours", "credits": "credits", "points": "points", "days": "days", "items": "items",
         "enemies": "enemy", "monsters": "monster", "levels": "level", "planets": "planet", "players": "player",
         "durations": "duration", "speeds": "speed", "multipliers": "multiplier"}
_NOISE = frozenset(("m", "enabled", "sfx", "audio", "clip", "clips", "anim", "animation", "icon", "sprite", "prefab", "mesh", "material", "color"))


def tokens(s):
    """'quotaVariables.startingQuota' -> ['quota', 'variables', 'starting', 'quota'] (lower case, plural stems folded)."""
    out = []
    for part in re.split(r"[.\[\]_/ :\-]+", str(s)):
        for t in _SPLIT.findall(part):
            t = t.lower()
            out.append(_STEM.get(t, t))
    return [t for t in out if t and not t.isdigit()]


def strip_index(path):
    return re.sub(r"\[\d+\]", "[]", path)


# ---------------------------------------------------------------------------------------------------------------------
# loading: everything is normalised to {class: {"kind": 0|1, "objects": [{"name": str, "fields": {flat path: value}}]}}
# ---------------------------------------------------------------------------------------------------------------------
def _flatten(tree, prefix=""):
    """nested typetree dict (dataobjects.json) -> flat {path: leaf}; arrays also get `path` = length like the DATA pack."""
    out = {}
    if isinstance(tree, dict):
        if "$ref" in tree:
            out[prefix] = (tree.get("$ref"), tree.get("$file", 0))
        elif "$bytes" in tree:
            out[prefix] = None
        else:
            for k, v in tree.items():
                out.update(_flatten(v, (prefix + "." if prefix else "") + k))
    elif isinstance(tree, list):
        out[prefix] = len(tree)
        for i, v in enumerate(tree):
            out.update(_flatten(v, "%s[%d]" % (prefix, i)))
    else:
        out[prefix] = tree
    return out


def normalize(doc):
    """decoded dict ({classes:[{name, kind, objects:[{name, fields:{}}]}]}) or data_json doc ({classes:{name:{kind, objects}}})."""
    out = {}
    cl = doc.get("classes", [])
    items = ((c["name"], c) for c in cl) if isinstance(cl, list) else cl.items()
    for name, c in items:
        kind = c.get("kind", 0)
        kind = 1 if kind in (1, "scriptable") else 0
        objs = []
        for o in c.get("objects", []):
            f = o.get("fields", {})
            if not isinstance(cl, list):                        # data_json: nested typetree per object; decoded dict (list form) is already flat
                f = _flatten(f)
            f = {k: (tuple(v) if isinstance(v, list) else v) for k, v in f.items()}   # decoded JSON stores refs as [pathId, fileId]
            objs.append({"name": str(o.get("name", "")), "fields": f, "file": o.get("file", ""), "path_id": o.get("path_id", 0)})
        key = name
        if key in out:                                           # same class from a second input: merge objects
            out[key]["objects"].extend(objs)
        else:
            out[key] = {"kind": kind, "objects": objs}
    return out


def load(path):
    """a `.gup` pack (DATA section), a dataobjects JSON or a decoded-dict JSON -> normalised tables."""
    with open(path, "rb") as fh:
        b = fh.read()
    if b[:4] == b"GUP1":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import unitygame as ug                                   # lazy: only the pack route needs the converter
        s = ug.read_pack(b)
        if "DATA" not in s:
            raise ValueError("pack has no DATA section: %s" % path)
        names = s["STRS"][0].decode("utf-8").split("\n")
        return normalize(ug.decode_data_section(s["DATA"][0], names))
    return normalize(json.loads(b.decode("utf-8")))


def merge(*tables):
    out = {}
    for t in tables:
        for k, v in t.items():
            if k in out:
                out[k]["objects"].extend(v["objects"])
            else:
                out[k] = {"kind": v["kind"], "objects": list(v["objects"])}
    return out


# ---------------------------------------------------------------------------------------------------------------------
# value helpers
# ---------------------------------------------------------------------------------------------------------------------
def _kind(v):
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        return "str"
    return "other"


def column(objs, path):
    """values of one field path over all objects that have it (refs / None dropped)."""
    return [o["fields"][path] for o in objs if path in o["fields"] and o["fields"][path] is not None and not isinstance(o["fields"][path], tuple)]


def _type_fit(want, vals):
    """how well the observed leaf types fit the wanted slot type (DATA stores bool as 0/1 ints, small ints may be floats)."""
    if not vals:
        return 0.0
    ks = {_kind(v) for v in vals}
    nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if want == "str":
        return 1.0 if ks == {"str"} else 0.0
    if "str" in ks:
        return 0.0
    if want == "bool":
        return 1.0 if all(v in (0, 1, True, False) for v in nums) and len(nums) == len(vals) else 0.0
    if want == "int":
        return 1.0 if all(float(v) == int(v) for v in nums) else 0.3
    if want == "float":
        return 1.0 if any(float(v) != int(v) for v in nums) else 0.6       # whole-number floats (60.0) are common
    return 0.5


def _range_fit(pred, vals):
    nums = [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if pred is None:
        return 0.7
    if not nums:
        return 0.0
    lo, hi = min(nums), max(nums)
    distinct = len(set(nums))
    if pred == "unique":
        return 1.0 if distinct == len(nums) and len(nums) > 1 else (0.5 if distinct > 1 else 0.0)
    if pred == "weight":
        return 1.0 if 0.0 <= lo and hi <= 20 else 0.2
    if pred == "money":
        return 1.0 if 0 <= lo and hi <= 1e7 and hi >= 1 else 0.2
    if pred == "hp":
        return 1.0 if 1 <= lo and hi <= 100000 else 0.2
    if pred == "small":
        return 1.0 if 0 <= lo and hi <= 500 else 0.3
    if pred == "days":
        return 1.0 if 1 <= lo and hi <= 400 else 0.2
    if pred == "speed":
        return 1.0 if 0 < lo and hi <= 200 else 0.2
    if pred == "unit":
        return 1.0 if 0.0 <= lo and hi <= 1.0 else 0.3
    if pred == "positive":
        return 1.0 if lo >= 0 and hi > 0 else 0.1
    return 0.5


def _name_score(path, syns, must, forbid, group_tokens=()):
    """0..1: how well the field NAME matches the slot. group tokens (class / struct prefix) count at 20 % weight."""
    ft = tokens(path.rsplit(".", 1)[-1])
    ft = [t for t in ft if t not in _NOISE]
    all_t = set(ft)
    if not ft:
        return 0.0, ""
    if any(f in all_t for f in forbid):
        return 0.0, "forbidden token"
    best, why = 0.0, ""
    for syn in syns:
        sset = set(syn)
        if list(syn) == ft:
            sc, w = 1.0, "name == %s" % "_".join(syn)
        elif sset <= all_t:
            extra = len(all_t - sset)
            sc, w = max(0.55, 0.9 - 0.12 * extra), "has %s" % "+".join(syn)
        else:
            gt = set(group_tokens)
            if sset <= (all_t | gt) and (sset & all_t):                # slot words partly in the struct / class name
                sc, w = 0.55, "%s via struct name" % "+".join(syn)
            else:
                part = len(sset & all_t) / float(len(sset))
                sc, w = 0.45 * part, "partial %s" % "+".join(syn) if part else ""
        if sc > best:
            best, why = sc, w
    if must and not all(any(t.startswith(m) for t in all_t | set(group_tokens)) for m in must):
        best *= 0.4
        why += " (missing must %s)" % "+".join(must)
    return best, why


# ---------------------------------------------------------------------------------------------------------------------
# role detection
# ---------------------------------------------------------------------------------------------------------------------
def _scalar_paths(objs):
    """flat scalar leaf paths of a class (array index folded), skipping curves / engine noise, in first-seen order."""
    seen, out = set(), []
    for o in objs:
        for p, v in o["fields"].items():
            if isinstance(v, tuple) or "m_Curve" in p or "m_PersistentCalls" in p or p.startswith("m_"):
                continue
            sp = strip_index(p)
            if "[" in sp:
                continue
            if sp not in seen:
                seen.add(sp)
                out.append(sp)
    return out


def _groups(cname, objs):
    """virtual groups: the class itself + every dotted prefix that holds >= 3 scalar leaves (e.g. 'TimeOfDay.quotaVariables')."""
    paths = _scalar_paths(objs)
    gs = {cname: (objs, [p for p in paths if "." not in p], ())}
    by = {}
    for p in paths:
        if "." in p:
            by.setdefault(p.rsplit(".", 1)[0], []).append(p)
    for pre, ps in sorted(by.items()):
        if len(ps) >= 3 and not any(x in pre for x in ("color", "Color", "position", "rotation", ".x")) and not re.search(r"\.[xyzrgba]$", ps[0]):
            gs[cname + "." + pre] = (objs, ps, tuple(tokens(pre)))
    return gs


def role_scores(gname, objs, paths, kind, extra_tokens=()):
    """role -> (score, reasons) for one group."""
    ctoks = set(tokens(gname)) | set(extra_tokens)
    out = {}
    for role, hints in ROLE_HINTS.items():
        sc, why = 0.0, []
        hit = ctoks & set(hints)
        if hit:
            sc += 0.35
            why.append("class/struct name has %s" % "+".join(sorted(hit)))
        slots = SLOTS[role]
        found = 0
        for slot, (syns, _t, _r, must, forbid) in slots.items():
            if any(_name_score(p, syns, must, forbid, tuple(ctoks))[0] >= 0.7 for p in paths):
                found += 1
        cov = found / float(len(slots))
        if found >= 2:
            sc += 0.8 * cov
            why.append("%d/%d slot names present" % (found, len(slots)))
        if role in TABLE_ROLES and len(objs) >= 3:
            sc += 0.1
            why.append("%d rows" % len(objs))
        if role in TABLE_ROLES and len(objs) < 2 and kind != 1:
            sc *= 0.7
        out[role] = (min(sc, 1.0), why)
    return out


def _family_groups(tables):
    """classes with >= 70 % identical field names and a shared name suffix token (HoarderBugAI, CrawlerAI, ...) form one row table."""
    names = sorted(tables)
    sig = {c: set(strip_index(p) for p in _scalar_paths(tables[c]["objects"])) for c in names}
    fam = {}
    for c in names:
        if not sig[c] or len(tables[c]["objects"]) != 1:
            continue
        t = tokens(c)
        if not t:
            continue
        fam.setdefault(t[-1], []).append(c)
    out = {}
    for suffix, cs in fam.items():
        if len(cs) < 4:
            continue
        core = set.intersection(*(sig[c] for c in cs))
        if len(core) < 8:
            continue
        # keep only members that really share the base fields (>= 70 % of their own set is the common core)
        mem = [c for c in cs if len(core) / float(len(sig[c])) >= 0.3]
        if len(mem) >= 4:
            out["*" + suffix] = mem
    return out


# ---------------------------------------------------------------------------------------------------------------------
# mapping
# ---------------------------------------------------------------------------------------------------------------------
def _score_slot(slot, spec, objs, paths, group_tokens):
    syns, want, pred, must, forbid = spec
    cands = []
    for p in paths:
        ns, why = _name_score(p, syns, must, forbid, group_tokens)
        if ns < 0.5:
            continue
        vals = column(objs, p)
        if not vals:
            continue
        ts = _type_fit(want, vals)
        rs = _range_fit(pred, vals)
        if want == "str":
            rs = 0.8
        const = len({repr(v) for v in vals}) <= 1 and len(vals) > 2 and pred != "weight"
        conf = 0.55 * ns + 0.25 * ts + 0.2 * rs
        if ts == 0.0:
            conf *= 0.3
        reasons = [why, "type %s fits %.0f%%" % (want, 100 * ts)]
        if pred:
            reasons.append("range '%s' fits %.0f%%" % (pred, 100 * rs))
        if const:
            conf *= 0.85
            reasons.append("constant over all rows")
        nums = [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        cands.append(dict(path=p, conf=round(min(conf, 1.0), 3), reasons=reasons, n=len(vals), unique=len({repr(v) for v in vals}) / float(len(vals)),
                          range=[min(nums), max(nums)] if nums else None))
    cands.sort(key=lambda c: (-c["conf"], c["path"]))
    return cands


def _pick_unique(per_slot):
    """one path may fill only one slot: greedy by confidence, losers fall back to their next candidate."""
    taken, out = {}, {}
    order = sorted(per_slot, key=lambda s: -(per_slot[s][0]["conf"] if per_slot[s] else 0))
    for slot in order:
        for c in per_slot[slot]:
            if c["path"] not in taken:
                taken[c["path"]] = slot
                out[slot] = c
                break
    return out


def _spawn_lists(objs, role):
    """arrays of structs with a weight leaf + reference -> {slot: {path, weight}}; the list kind comes from the array NAME."""
    lens, kids = {}, {}
    for o in objs:
        for p, v in o["fields"].items():
            m = re.match(r"^([A-Za-z_][\w.]*)\[0\]\.([\w.]+)$", p)
            if m:
                kids.setdefault(m.group(1), {})[m.group(2)] = v
            if p in o["fields"] and isinstance(v, int) and not isinstance(v, bool) and ("[" not in p) and "." not in p:
                lens.setdefault(p, []).append(v)
    out = {}
    for arr, ch in sorted(kids.items()):
        if "." in arr:
            continue
        w = [k for k in ch if k.split(".")[-1].lower() in WEIGHT_NAMES]
        refs = [k for k, v in ch.items() if isinstance(v, tuple)]
        if not w or not refs or not any(lens.get(arr, [0])):
            continue
        at = tokens(arr)
        kind = None
        for hint, name in LIST_KINDS:
            if hint in at:
                kind = name
                break
        if kind is None:
            kind = "spawns_" + "_".join(at)
        if kind in ("scrap_spawns",) and role != "levels":
            continue
        conf = 0.85 if kind != "spawns_" + "_".join(at) else 0.5
        out[kind] = dict(array=arr, weight=w[0], ref=refs[0], conf=conf,
                         reasons=["array of structs with weight '%s' next to reference '%s'" % (w[0], refs[0]), "array name tokens %s" % "+".join(at)])
    return out


def _entry(role, gname, score, why, objs, paths, gtoks, cls_kind):
    per = {slot: _score_slot(slot, spec, objs, paths, gtoks) for slot, spec in SLOTS[role].items()}
    per = {s: c for s, c in per.items() if c}
    chosen = _pick_unique(per)
    fields, suggest, alts = {}, {}, {}
    for slot, c in chosen.items():
        fields[slot] = c["path"]
        suggest[slot] = dict(path=c["path"], confidence=c["conf"], unique=round(c["unique"], 3), reasons=[r for r in c["reasons"] if r], rows=c["n"], range=c["range"])
        runners = [dict(path=x["path"], confidence=x["conf"]) for x in per[slot] if x["path"] != c["path"]][:2]
        if runners:
            alts[slot] = runners
    return fields, suggest, alts


def suggest(tables, min_conf=0.45, min_role=0.45):
    """normalised tables -> profile dict {rev, kit, suggest}."""
    kit, sug, joins = {}, {}, []
    cand = []                                                    # (role score, role, group name, objs, paths, gtoks, kind, rows-are)
    for cname in sorted(tables):
        t = tables[cname]
        if not t["objects"]:
            continue
        for gname, (objs, paths, gtoks) in _groups(cname, t["objects"]).items():
            for role, (sc, why) in role_scores(gname, objs, paths, t["kind"], gtoks).items():
                if sc >= min_role and (role not in TABLE_ROLES or len(objs) >= 3):   # a one-row class is not a table
                    cand.append((sc, role, gname, cname, objs, paths, gtoks, t["kind"], why, "objects"))
    for fam, members in sorted(_family_groups(tables).items()):
        objs = [tables[m]["objects"][0] for m in members]
        for o, m in zip(objs, members):
            o["name"] = m                                        # the row id of a class family is the class name
        paths = sorted(set.intersection(*(set(strip_index(p) for p in _scalar_paths([o])) for o in objs)))
        for role, (sc, why) in role_scores(fam, objs, paths, 0, tokens(fam)).items():
            if sc + 0.1 >= min_role:                             # a cluster of look-alike classes is evidence of a row table (inclusion only)
                cand.append((sc - 0.001, role, fam, fam, objs, paths, tuple(tokens(fam)), 0, why, "class family of %d" % len(members)))
    cand.sort(key=lambda c: (-c[0], c[2]))
    used = set()
    for sc, role, gname, cname, objs, paths, gtoks, kind, why, rows in cand:
        # a role can be served by several sources (class + struct + family); every slot keeps its best candidate over all of them
        entry = _entry(role, gname, sc, why, objs, paths, gtoks, kind)
        fields, s, alts = entry
        if not fields:
            continue
        key = (role, gname)
        if key in used:
            continue
        used.add(key)
        slot_best = kit.get(role, {})
        e = slot_best.setdefault("sources", [])
        e.append(dict(type=gname, rows=rows, role_score=round(sc, 3), why=why, fields=fields))
        sug.setdefault(role, {}).setdefault("sources", []).append(dict(type=gname, suggest=s, alternates=alts))
        kit[role] = slot_best
        if role in TABLE_ROLES or role == "levels":
            for kind_name, info in _spawn_lists(objs, role).items():
                kit[role].setdefault("lists", {})[kind_name] = dict(array=info["array"], weight=info["weight"], ref=info["ref"])
                sug[role].setdefault("lists", {})[kind_name] = dict(confidence=info["conf"], reasons=info["reasons"])
    # collapse: per role, per slot the best confidence over all sources; weak sources only contribute when they win a slot
    profile = {}
    for role, d in kit.items():
        srcs = sorted(zip(d["sources"], sug[role]["sources"]), key=lambda x: (x[0]["type"].startswith("*"), -x[0]["role_score"], x[0]["type"]))
        per_slot = {}
        for rank, (src, ssrc) in enumerate(srcs):
            for slot, info in ssrc["suggest"].items():
                if info["confidence"] < min_conf:
                    continue
                if rank == 0 or slot not in per_slot:               # the best-scoring source owns its slots; others only fill gaps
                    per_slot[slot] = (src["type"], info, src)
        if not per_slot:
            continue
        main = srcs[0][0]["type"]
        if not any(t == main for t, _i, _s in per_slot.values()):
            main = sorted({t for t, _i, _s in per_slot.values()})[0]
        row = dict(type=main, fields={}, also={})
        for slot, (typ, info, src) in sorted(per_slot.items()):
            if typ == main:
                row["fields"][slot] = info["path"]
            else:
                row["also"].setdefault(typ, {})[slot] = info["path"]
        if not row["also"]:
            row.pop("also")
        if role in ("items", "levels"):
            idc = per_slot.get("id")
            if idc is None or idc[1]["confidence"] < 0.7 or idc[1].get("unique", 1.0) < 0.9:
                row["id"] = "$name"
                row["fields"].pop("id", None)
            else:
                row["id"] = idc[1]["path"]
        elif role == "enemies":
            row["id"] = "$name"
        lists = d.get("lists")
        if lists:
            row["lists"] = lists
        row["confidence"] = {s: info["confidence"] for s, (t, info, src) in sorted(per_slot.items())}
        row["reasons"] = {s: info["reasons"] for s, (t, info, src) in sorted(per_slot.items())}
        row["ranges"] = {s: info["range"] for s, (t, info, src) in sorted(per_slot.items()) if info["range"]}
        profile[role] = row
    missing = {role: [s for s in SLOTS[role] if s not in profile.get(role, {}).get("fields", {}) and not any(s in v for v in profile.get(role, {}).get("also", {}).values())
                      and not (s == "id" and profile.get(role, {}).get("id") == "$name")]
               for role in SLOTS if role in profile}
    for role in SLOTS:
        if role not in profile:
            missing[role] = ["(role not found)"]
    joins = _join_hints(tables, profile)
    # DeepSeek / human review list: weakest first
    review = sorted(({"role": r, "slot": s, "path": row["fields"][s], "confidence": c}
                     for r, row in profile.items() for s, c in row["confidence"].items() if s in row["fields"] and c < 0.75),
                    key=lambda x: (x["confidence"], x["role"], x["slot"]))
    kit_out = {}
    for role, row in profile.items():
        k = dict(type=row["type"], id=row.get("id", "$name"), fields=row["fields"])
        if "also" in row:
            k["also"] = row["also"]
        if "lists" in row:
            k["lists"] = row["lists"]
        kit_out[role] = k
    return dict(rev=REV, kit=kit_out,
                suggest=dict(per_role={r: dict(confidence=row["confidence"], reasons=row["reasons"], ranges=row["ranges"]) for r, row in profile.items()},
                             missing=missing, joins=joins, review=review, min_conf=min_conf))


def _join_hints(tables, profile):
    """enemy rows from a table (EnemyType) vs class-family rows (xxxAI): fuzzy name match -> which class carries the per-type hp."""
    ent = profile.get("enemies")
    if not ent:
        return []
    rows = {}
    for cname, t in tables.items():
        if cname == ent["type"] or not ent["type"] in tables:
            continue
    src = tables.get(ent["type"])
    fam = [m for m in tables if m.endswith("AI") and len(tables[m]["objects"]) == 1]
    out = []
    if not src or ent["type"].startswith("*"):
        return out
    nm = ent["fields"].get("name")
    for o in src["objects"]:
        n = str(o["fields"].get(nm, o["name"])) if nm else o["name"]
        a = "".join(tokens(n))
        best = max(((difflib.SequenceMatcher(None, a, "".join(tokens(f)[:-1])).ratio(), f) for f in fam), default=(0, ""))
        if best[0] >= 0.62:
            out.append(dict(row=n, class_=best[1], confidence=round(best[0], 2)))
    return sorted(out, key=lambda x: x["row"])


def review_brief(result):
    """short text for the second reader (DeepSeek): each weak mapping in one line, no per-object data, ranges only."""
    lines = ["Check each proposed Unity field -> kit slot mapping. Answer OK / WRONG(<better path>) per line.", ""]
    for r in result["suggest"]["review"]:
        row = result["suggest"]["per_role"][r["role"]]
        lines.append("%s.%s <- %s (conf %.2f; %s; range %s)" % (r["role"], r["slot"], r["path"], r["confidence"],
                                                                 "; ".join(row["reasons"].get(r["slot"], [])[:2]), row["ranges"].get(r["slot"], "-")))
    miss = result["suggest"]["missing"]
    lines.append("")
    lines.append("Not found (probably hard-coded in game code, needs a code-constant pass): " +
                 ", ".join("%s: %s" % (r, "/".join(s)) for r, s in sorted(miss.items()) if s))
    return "\n".join(lines)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--out", default="")
    ap.add_argument("--min-conf", type=float, default=0.45)
    ap.add_argument("--brief", action="store_true", help="print the review brief instead of the JSON")
    a = ap.parse_args(argv)
    res = suggest(merge(*[load(p) for p in a.inputs]), min_conf=a.min_conf)
    text = json.dumps(res, indent=1, sort_keys=True)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    if a.brief:
        print(review_brief(res))
    elif not a.out:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
