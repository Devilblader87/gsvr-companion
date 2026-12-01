"""GoldSrc (Half-Life / Opposing Force / Blue Shift) .sav reader, level grain (docs/save_import_export.md of the world repo).

A .sav is "JSAV" + version 0x71 + the game header block (GameHeader: mapCount, mapName, comment) + a token table, followed by embedded
level files (name[260] + length + bytes, "<map>.HL1" = the level state, "VALV"). Everything is little endian. A block is a field list:
field = u16 size, u16 token, size bytes; the token is an index into the file's token table (hash slots: only used slots hold a name).
A block header is a field whose value is an int (the number of fields that follow) and whose token is the block name (ENTVARS, PLAYER ...).

What is read (level grain, nothing of the engine's entity state is kept):
  map (Save Header.mapName of the current level file), skill (Save Header.skillLevel), health + armorvalue + weapons (ENTVARS of the player entity;
  bit 31 of `weapons` = the HEV suit), the player's weapon entities (class, clip, ammo types), the pools m_rgAmmo[32], the active item.
The file is untrusted: size caps, bounds on every read, token / block counts bounded, nothing is executed, no path is built from its content.
"""
import struct

MAX_FILE = 16 * 1024 * 1024
MAX_FIELDS = 200000
MAX_ENTITIES = 20000
VERSION = 0x71
SUIT_BIT = 0x80000000


class SavError(ValueError):
    pass


def _tokens(b, off, count, size):
    if count < 1 or count > 65536 or size < count or off + size > len(b):
        raise SavError("bad token table")
    toks, o, end = [], off, off + size
    for _ in range(count):
        e = b.find(b"\0", o, end)
        if e < 0:
            raise SavError("token table cut")
        toks.append(b[o:e].decode("latin-1"))
        o = e + 1
    if o != end:
        raise SavError("token table size mismatch")
    return toks, end


def _fields(data, toks, start, length):
    """Yield (name, bytes) of the fields in data[start:start+length]; stops quietly at a truncated field (never reads outside)."""
    i, end, n = start, min(start + length, len(data)), 0
    while i + 4 <= end:
        sz, tk = struct.unpack_from("<HH", data, i)
        if i + 4 + sz > end or n > MAX_FIELDS:
            raise SavError("field overruns its block")
        yield (toks[tk] if tk < len(toks) else "?%d" % tk), data[i + 4:i + 4 + sz]
        i += 4 + sz
        n += 1


def _i(v, default=0):
    return struct.unpack("<i", v)[0] if len(v) == 4 else default


def _f(v, default=0.0):
    return struct.unpack("<f", v)[0] if len(v) == 4 else default


def _cstr(v):
    return v.split(b"\0")[0].decode("latin-1")


def parse_header(b):
    """-> (gameheader dict name -> bytes, level files [(name, bytes)])."""
    if len(b) > MAX_FILE or len(b) < 64:
        raise SavError("size")
    magic, ver, size, tcount, tsize = struct.unpack_from("<4sIIII", b, 0)
    if magic != b"JSAV" or ver != VERSION:
        raise SavError("not a GoldSrc JSAV v%d save" % VERSION)
    toks, o = _tokens(b, 20, tcount, tsize)
    if o + size > len(b):
        raise SavError("header block cut")
    gh = {}
    for n, v in _fields(b, toks, o, size):
        gh[n] = v
    files, p = [], o + size
    while p + 264 <= len(b) and len(files) < 4096:
        name = b[p:p + 260].split(b"\0")[0].decode("latin-1")
        ln = struct.unpack_from("<I", b, p + 260)[0]
        if p + 264 + ln > len(b):
            raise SavError("embedded file cut")
        files.append((name, b[p + 264:p + 264 + ln]))
        p += 264 + ln
    return gh, files


def parse_level(d):
    """The embedded VALV level file -> (toks, data, entity table, base of the entity data, Save Header dict)."""
    if len(d) < 32 or d[:4] != b"VALV":
        raise SavError("not a level file")
    magic, ver, size, ecount, tcount, tsize = struct.unpack_from("<4sIIIII", d, 0)
    if ver != VERSION or ecount > MAX_ENTITIES:
        raise SavError("level header")
    toks, o = _tokens(d, 24, tcount, tsize)
    data = d[o:o + size]
    if len(data) != size:
        raise SavError("level data cut")
    ents, cur, i = [], None, 0
    while i + 4 <= len(data):
        sz, tk = struct.unpack_from("<HH", data, i)
        if i + 4 + sz > len(data):
            raise SavError("entity table overrun")
        nm, v = (toks[tk] if tk < len(toks) else "?"), data[i + 4:i + 4 + sz]
        if nm == "ETABLE":
            cur = {}
            ents.append(cur)
            if len(ents) > ecount:
                raise SavError("entity table too long")
        elif nm in ("id", "location", "size", "flags") and cur is not None:
            cur[nm] = _i(v)
        elif nm == "classname" and cur is not None:
            cur[nm] = _cstr(v)
        else:
            break
        i += 4 + sz
    base, hdr = i, {}
    for n, v in _fields(data, toks, base, len(data) - base):
        if n in ("skillLevel", "mapName", "time") and n not in hdr:
            hdr[n] = v
        if n == "skyVec_z" or (n not in hdr and n == "Save Header" and False):
            break
        if n.startswith("sky") and "skillLevel" in hdr and "mapName" in hdr:
            break
    return toks, data, ents, base, hdr


def _entity_fields(toks, data, base, e):
    """name -> value bytes of one entity (the last occurrence wins; block headers are ignored). Bounds-checked."""
    loc, size = e.get("location", -1), e.get("size", 0)
    if loc < 0 or size <= 0 or base + loc + size > len(data):
        raise SavError("entity %s outside the level data" % e.get("classname"))
    out = {}
    for n, v in _fields(data, toks, base + loc, size):
        out[n] = v
    return out


def read(b):
    """Everything the importer needs, or SavError. Keys: map, skill, comment, health, armor, suit, weapons [{class, clip, ammo1, ammo2, id}], active (class),
    ammo {engine index: count}, notes [what was not read]."""
    gh, files = parse_header(b)
    cur = _cstr(gh.get("mapName", b""))
    comment = _cstr(gh.get("comment", b""))
    by = dict(files)
    notes = []
    d = by.get(cur + ".HL1")
    toks = data = ents = base = hdr = player = None
    if d is not None:
        toks, data, ents, base, hdr = parse_level(d)
        player = next((e for e in ents if e.get("flags", 0) & 0x80000000), None)
    if player is None:
        for name, d in files:                       # fall back: any level file that holds the player (older saves, transitions)
            if name.upper().endswith(".HL1") and d[:4] == b"VALV":
                toks, data, ents, base, hdr = parse_level(d)
                player = next((e for e in ents if e.get("flags", 0) & 0x80000000), None)
                if player is not None:
                    notes.append("player found in %s, not in %s.HL1" % (name, cur))
                    break
    if player is None:
        raise SavError("no player entity in any level file")
    pf = _entity_fields(toks, data, base, player)
    pid = player.get("id", 0)
    skill = _i(hdr.get("skillLevel", b""), 0)
    health = _f(pf.get("health", b""), 0.0)
    armor = _f(pf.get("armorvalue", b""), 0.0)
    wbits = _i(pf.get("weapons", b"")) & 0xFFFFFFFF
    ammo = {}
    ra = pf.get("m_rgAmmo", b"")
    for k in range(min(len(ra) // 4, 32)):
        n = struct.unpack_from("<i", ra, k * 4)[0]
        if n:
            ammo[k] = n
    weps, act = [], None
    byid = {e.get("id", 0): e for e in ents}
    for e in ents:
        cn = e.get("classname", "")
        if not cn.startswith("weapon_"):
            continue
        ef = _entity_fields(toks, data, base, e)
        if _i(ef.get("m_pPlayer", b""), 0) != pid or pid == 0:
            continue
        weps.append(dict(cls=cn, id=e.get("id", 0), clip=_i(ef.get("m_iClip", b""), -1), ammo1=_i(ef.get("m_iPrimaryAmmoType", b""), -1),
                         ammo2=_i(ef.get("m_iSecondaryAmmoType", b""), -1), src=_i(ef.get("m_iId", b""), 0)))
    ai = _i(pf.get("m_pActiveItem", b""), 0)
    if ai > 0 and ai in byid:
        act = byid[ai].get("classname")
    return dict(map=cur, skill=skill, comment=comment, health=health, armor=armor, suit=bool(wbits & SUIT_BIT), wbits=wbits, weapons=weps,
                active=act, ammo=ammo, longjump=_i(pf.get("m_fLongJump", b""), 0) != 0, player_fields=sorted(pf), notes=notes)


# ---- to the world's gs1 slot record -------------------------------------------------------------------------------------------------

# classname -> (weapon id of GsvrHlWeaponDb, primary ammo type, secondary ammo type) (our numbering: GsvrHlWeaponDb.Ammo*)
WEAPONS = {
    "weapon_crowbar": (1, 0, 0), "weapon_9mmhandgun": (2, 1, 0), "weapon_glock": (2, 1, 0), "weapon_357": (3, 2, 0), "weapon_python": (3, 2, 0),
    "weapon_9mmAR": (4, 1, 3), "weapon_mp5": (4, 1, 3), "weapon_crossbow": (6, 4, 0), "weapon_shotgun": (7, 5, 0), "weapon_rpg": (8, 6, 0),
    "weapon_gauss": (9, 7, 0), "weapon_egon": (10, 7, 0), "weapon_hornetgun": (11, 8, 0), "weapon_handgrenade": (12, 9, 0),
    "weapon_tripmine": (13, 11, 0), "weapon_satchel": (14, 10, 0), "weapon_snark": (15, 12, 0),
    "weapon_pipewrench": (32, 0, 0), "weapon_grapple": (34, 0, 0), "weapon_eagle": (35, 2, 0), "weapon_desert_eagle": (35, 2, 0),
    "weapon_m249": (39, 13, 0), "weapon_saw": (39, 13, 0), "weapon_sniperrifle": (40, 14, 0), "weapon_m40a1": (40, 14, 0),
    "weapon_displacer": (42, 7, 0), "weapon_sporelauncher": (43, 15, 0), "weapon_shockrifle": (44, 16, 0), "weapon_shockroach": (44, 16, 0),
    "weapon_knife": (59, 0, 0), "weapon_penguin": (60, 23, 0),
}


def mod_of_map(m):
    """Game directory of a level name: Opposing Force maps start with "of", Blue Shift with "ba_", the rest is Half-Life."""
    if m.startswith("of"):
        return "gearbox"
    if m.startswith("ba_"):
        return "bshift"
    return "valve"


def to_record(info, now_min, gid="0000imp0", name="*"):
    """gs1 record text (GsvrHubSaves) of one player from read(). `now_min` = UTC minutes since 1970. Returns (record, mod, dropped notes).
    The player's name is the placeholder "*": the world puts the importing player's own name in. Long jump / antidotes / keycards are not
    stored in a level-grain .sav (the world's progress baseline gives what the map needs)."""
    notes = list(info["notes"])
    if info["skill"] not in (1, 2, 3):
        raise SavError("skill %r outside 1..3" % info["skill"])
    mod = mod_of_map(info["map"])
    if not info["map"] or "/" in info["map"] or "|" in info["map"] or len(info["map"]) > 32:
        raise SavError("bad map name")
    w, a, eng = {}, {}, {}
    for x in info["weapons"]:
        row = WEAPONS.get(x["cls"])
        if not row:
            notes.append("weapon %s unknown, dropped" % x["cls"])
            continue
        wid, a1, a2 = row
        w[wid] = max(0, x["clip"])
        for ours, idx in ((a1, x["ammo1"]), (a2, x["ammo2"])):
            if ours and idx >= 0:
                eng[idx] = ours
    for idx, n in info["ammo"].items():
        t = eng.get(idx)
        if t is None:
            notes.append("ammo pool %d (%d) has no weapon, dropped" % (idx, n))
        elif n > 0:
            a[t] = max(a.get(t, 0), min(n, 9999))
    act = WEAPONS.get(info["active"] or "", (0,))[0]
    hp = max(1, min(int(round(info["health"])), 999))
    ar = max(0, min(int(round(info["armor"])), 999))
    entry = "|".join([name, str(hp), str(ar), str(1 if info["suit"] else 0), "0", "0", str(act),
                      ",".join("%d.%d" % (k, w[k]) for k in sorted(w)), ",".join("%d.%d" % (k, a[k]) for k in sorted(a))])
    head = "gs1|%s|%s/%s|%d|%d|1|kp|%s" % (mod, mod, info["map"], info["skill"], now_min, gid)
    return head + "\n" + entry, mod, notes
