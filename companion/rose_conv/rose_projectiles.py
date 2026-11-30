"""ROSE w51 PROJECTILES (companion-owned, like rose_skillvis.py: the vendored rose_effects.py stays byte-identical to rose-vrchat). docs/design/rose_w51_projectiles.md.

The w25 EFCT already flies the bullet of a skill (LIST_SKILL cell 71), of the equipped ammo (LIST_NATURAL cell 17) and of a ranged weapon (LIST_WEAPON cell 38), all
straight and homing. Three things of the original were still missing (rose-offline-client animation_effect_system.rs EFFECT_WEAPON_FIRE_BULLET, spawn_projectile_system.rs,
projectile_system.rs, hit_event_system.rs; rose-offline rose-data-irose effect_database.rs / item_database.rs):

1. The bullet MOVE TYPE (LIST_EFFECT cell 13: 1 linear, 2 parabola, 3 immediate; rose-data-irose IroseEffectBulletMoveType). Retail: every arrow (ammo row 191, bows 151,
   the cart arms) flies a parabola, everything else linear, no row is immediate. It rides in the reserved tail of the FILE record of the bullet's effect file:
       file record bytes 12..13 = u16 bulletMove (0 = not a bullet / unknown = linear, 1 linear, 2 parabola, 3 immediate); bytes 14..15 stay 0
   (per effect FILE, not per LIST_EFFECT row: no retail bullet file is used by two rows with different move types; on such a conflict the lowest row wins). Old runtimes ignore it.
2. The VEHICLE ARMS (LIST_PAT, the cart / castle gear weapon): while driving the original fires the arms' bullet (cell 55, LIST_EFFECT row) from the vehicle dummy 8 and
   hits with the arms' hit effect (cell 53, LIST_EFFECT row -> hit normal) instead of the hidden weapon's. New table in the reserved header words 45 / 46:
       header word 45 = vehicleCount ; 46 = vehicleOff ; record 8 (sorted): u16 patRow (LIST_PAT) ; u16 hit (file id) ; u16 bullet (file id) ; u16 bulletSpeed (cm / s)
   hit = the bullet row's hit normal when the arms fly a bullet (hit_event_system: the projectile's own effect id), else the cell 53 row's hit normal.
3. The HIT of a ranged weapon's own bullet: the original plays the hit normal of the BULLET's LIST_EFFECT row on arrival (the projectile carries that effect id). LIST_WEAPON
   cell 39 is empty for every retail ranged weapon, so the weapon record's hit was 0 and a remote archer's arrow (no ammo known) landed without a spark. A weapon with a bullet
   gets the bullet row's hit (a melee weapon keeps cell 39).

The section's version stays 3 (EFCT); PACK_REV avatar 7 rebuilds the avatar pack only. No number or text of the game is committed: read from the player's own client.
"""
import struct

import rosefmt as F
import rose_effects as E

HDR_VEH_COUNT, HDR_VEH_OFF = 45, 46
VEH_STRIDE = 8
VEH = struct.Struct('<4H')
FILE_MOVE_OFF = 12                  # byte offset of bulletMove in the 16 byte FILE record
MOVE_LINEAR, MOVE_PARABOLA, MOVE_IMMEDIATE = 1, 2, 3
EFFECT_MOVE_CELL = 13               # LIST_EFFECT: bullet move type
EFFECT_BULLET_CELL = 11             # LIST_EFFECT: bullet effect file
WEAPON_BULLET_CELL = 38             # LIST_WEAPON: bullet effect id
PAT_HIT_CELL, PAT_BULLET_CELL = 53, 55          # LIST_PAT: vehicle hit effect id, bullet effect id (rose-data-irose item_database get_vehicle_*)
assert VEH.size == VEH_STRIDE

_orig = {}


def _int(c, i, default=0):
    try:
        v = str(c[i]).strip()
    except IndexError:
        return default
    return int(v) if v.lstrip('-').isdigit() else default


def _fe(file_stb):
    fe = {}
    for r in range(file_stb['rows']):
        c = file_stb['cells'][r]
        if len(c) > 1 and str(c[1]).strip():
            fe[r] = E._norm(str(c[1]))
    return fe


def move_types(list_stb):
    """LIST_EFFECT -> {bullet file id: move type 1..3} (rows without a bullet file or with an unknown move type are skipped; the lowest row wins a conflict)"""
    out = {}
    if list_stb is None:
        return out
    for r in range(1, list_stb['rows']):
        c = list_stb['cells'][r]
        f, m = _int(c, EFFECT_BULLET_CELL), _int(c, EFFECT_MOVE_CELL)
        if f > 0 and MOVE_LINEAR <= m <= MOVE_IMMEDIATE and f not in out:
            out[f] = m
    return out


def weapon_bullet_hits(b, fe, list_stb, weapon_stb, weapons):
    """the weapon rows that fly a bullet take the bullet row's hit normal (hit_event_system: the projectile's effect id); melee rows keep cell 39. In place, -> rows changed"""
    if weapon_stb is None:
        return 0
    n = 0
    for w in weapons:
        if not w.get('bullet') or w['id'] >= weapon_stb['rows']:
            continue
        hn = E.effect_parts(list_stb, _int(weapon_stb['cells'][w['id']], WEAPON_BULLET_CELL))[0]
        h = E.resolve_file(b, fe, hn)
        if h and h != w['hit']:
            w['hit'] = h
            n += 1
    return n


def vehicle_rows(b, fe, list_stb, pat_stb):
    """LIST_PAT rows with an arms hit or bullet effect -> [dict(id, hit, bullet, speed)] (the files are added to the effect builder b: the shared atlas / mesh tables)"""
    out = []
    if pat_stb is None:
        return out
    for n in range(1, min(pat_stb['rows'], 65536)):
        c = pat_stb['cells'][n]
        he, be = _int(c, PAT_HIT_CELL), _int(c, PAT_BULLET_CELL)
        if he <= 0 and be <= 0:
            continue
        bhn, _bc, bul, speed = E.effect_parts(list_stb, be)
        bullet = E.resolve_file(b, fe, bul)
        hit = E.resolve_file(b, fe, bhn) if bullet else 0
        if not hit:
            hit = E.resolve_file(b, fe, E.effect_parts(list_stb, he)[0])
        if bullet or hit:
            out.append(dict(id=n, hit=hit, bullet=bullet, speed=E._u16(speed) if bullet else 0))
    return out


def _wrap_build_tables(orig):
    def build_tables(read, file_stb, list_stb, skill_stb, npc_stb=None, weapon_stb=None, *a, **kw):
        skills, npcs, weapons, b = orig(read, file_stb, list_stb, skill_stb, npc_stb, weapon_stb, *a, **kw)
        fe = _fe(file_stb)
        b.bullet_moves = move_types(list_stb)
        b.weapon_hits_fixed = weapon_bullet_hits(b, fe, list_stb, weapon_stb, weapons)
        try:
            pat = F.stb(read('3DDATA/STB/LIST_PAT.STB'))
        except KeyError:
            pat = None
        b.vehicles = vehicle_rows(b, fe, list_stb, pat)
        return skills, npcs, weapons, b
    build_tables.__doc__ = orig.__doc__
    return build_tables


def set_file_moves(data, moves):
    """an encoded EFCT section with bulletMove written into the FILE records of the bullet files (bytes 12..13); files without a move type keep 0"""
    if not moves:
        return data
    n, o = struct.unpack_from('<II', data, 4)
    out = bytearray(data)
    for i in range(n):
        r = o + i * E.FILE.size
        m = moves.get(struct.unpack_from('<H', out, r)[0], 0)
        if m:
            struct.pack_into('<H', out, r + FILE_MOVE_OFF, m)
    return bytes(out)


def append_vehicles(data, rows):
    """an encoded EFCT section + the vehicle table at its end (4-byte aligned), header words 45 / 46 set"""
    if not rows:
        return data
    rows = sorted(rows, key=lambda r: r['id'])
    if [r['id'] for r in rows] != sorted(set(r['id'] for r in rows)):
        raise ValueError('EFCT vehicle ids not unique')
    pad = bytes((-len(data)) % 4)
    off = len(data) + len(pad)
    body = b''.join(VEH.pack(E._u16(r['id']), E._u16(r['hit']), E._u16(r['bullet']), E._u16(r['speed'])) for r in rows)
    out = bytearray(data + pad + body)
    struct.pack_into('<I', out, 4 * HDR_VEH_COUNT, len(rows))
    struct.pack_into('<I', out, 4 * HDR_VEH_OFF, off)
    return bytes(out)


def dec_vehicles(d):
    """-> [(id, hit, bullet, speed)] of an EFCT section ([] without the table); ValueError on a bad table (GsvrRoseFx.Valid)"""
    n, o = struct.unpack_from('<I', d, 4 * HDR_VEH_COUNT)[0], struct.unpack_from('<I', d, 4 * HDR_VEH_OFF)[0]
    if n == 0:
        return []
    if n > 65535 or o < E.HDR.size or o % 4 or o + n * VEH_STRIDE > len(d):
        raise ValueError('bad EFCT vehicle table')
    rows = [VEH.unpack_from(d, o + i * VEH_STRIDE) for i in range(n)]
    ids = [r[0] for r in rows]
    if ids != sorted(set(ids)):
        raise ValueError('EFCT vehicle table not sorted')
    return rows


def dec_file_moves(d):
    """-> {file id: bulletMove} of an EFCT section (only the non-zero ones); ValueError on a move type above 3 or a used tail (bytes 14..15)"""
    n, o = struct.unpack_from('<II', d, 4)
    out = {}
    for i in range(n):
        r = o + i * E.FILE.size
        fid, m, z = struct.unpack_from('<H', d, r)[0], struct.unpack_from('<H', d, r + FILE_MOVE_OFF)[0], struct.unpack_from('<H', d, r + FILE_MOVE_OFF + 2)[0]
        if m > MOVE_IMMEDIATE or z:
            raise ValueError('bad EFCT file bullet move')
        if m:
            out[fid] = m
    return out


def _wrap_enc_efct(orig):
    def enc_efct(b, skills, npcs=(), weapons=()):
        data = set_file_moves(orig(b, skills, npcs, weapons), getattr(b, 'bullet_moves', None))
        return append_vehicles(data, getattr(b, 'vehicles', None))
    enc_efct.__doc__ = orig.__doc__
    return enc_efct


def install():
    """wraps rose_effects.build_tables / enc_efct once (idempotent); after rose_skillvis.install (its ammo table stays where it is, the vehicle table follows it)"""
    if _orig:
        return
    _orig['build_tables'] = E.build_tables
    _orig['enc_efct'] = E.enc_efct
    E.build_tables = _wrap_build_tables(_orig['build_tables'])
    E.enc_efct = _wrap_enc_efct(_orig['enc_efct'])
