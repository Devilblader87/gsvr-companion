"""ROSE w47 CLAN MATERIALS (companion-owned, like rose_zonerow.py: the vendored converter files stay byte-identical to rose-vrchat): drop rows for the clan quest materials.

Owner decision 2026-11-26: the materials / quest items that the clan quests ask for (docs/design/rose_w20_quest_audit.md, rose_quests_runtime.md) and that no reward, shop or
monster of the world provides come as DROP ROWS on fitting clan-field monsters, at low rates:

  Junon Clan Field (zone 11):       12006 12007 12008 12014 12036 12037                  (the ore / wood of the Junon clan quests, 2751-2753)
  Clan Field (15), Luna Clan Field (59): 12405 12451 12452 12453 13498 13512 13609        (the Luna clan quests: materials, the surgeon's coupons, quest items)

How a row rolls (rose_gameplay.py module docstring): with the monster's item drop rate one of its 30 slots is picked uniformly, so ONE slot with the item = 1/30 of the
monster's item rolls (about 3 % of them; the monsters' own rates are 20 - 50 %, so roughly 1 kill in 100 gives a material). Only EMPTY slots (0) are used, never an existing
item or pool redirect, and an item that the row already has is not added twice. The items go round-robin to the zone's monster types in npc id order: every item lands on at
least one type, and with more types than items on several (n // items copies, spread). A zone pack without monsters, a row without an empty slot and the zone row (npc 0)
are left as they are. No id table of the game is committed: the codes below are the quest conditions' item numbers; names, icons and prices come from the player's client.

`install()` wraps rose_gameplay.drop_rows (rose_pack calls it through the module attribute); it must be installed AFTER rose_zonerow (ZONE is set by rose_conv._zone_bytes).
"""
import rose_gameplay as G
import rose_zonerow as Z

JUNON_CLAN = (12006, 12007, 12008, 12014, 12036, 12037)
LUNA_CLAN = (12405, 12451, 12452, 12453, 13498, 13512, 13609)
CLAN_MATERIALS = {11: JUNON_CLAN, 15: LUNA_CLAN, 59: LUNA_CLAN}          # zone id -> item codes
_orig = None


def targets(n, k, items):
    """record indices (0..n-1) that item k of `items` goes to: n // len(items) copies (at least 1) spread by len(items)"""
    if n <= 0 or not items:
        return []
    copies = max(1, n // len(items))
    out = []
    for j in range(copies):
        i = (k + j * len(items)) % n
        if i not in out:
            out.append(i)
    return out


def add_materials(rows, items):
    """rows = DROP row dicts (rose_gameplay.drop_rows) -> new rows with `items` put into empty slots of the monster records (npc != 0), the input is not changed"""
    rows = [dict(r, slots=list(r['slots'])) for r in rows]
    mon = sorted((i for i, r in enumerate(rows) if r['npc'] != Z.ZONE_DROP_NPC), key=lambda i: rows[i]['npc'])
    n = len(mon)
    for k, code in enumerate(items):
        placed = 0
        want = len(targets(n, k, items))
        for t in targets(n, k, items) + [(k + q) % n for q in range(1, n)]:          # the spread targets first, then any other record when a row is full
            if placed >= want or n == 0:
                break
            r = rows[mon[t]]
            if code in r['slots'] or code in [x for p in r['pools'] for x in p]:
                continue
            if 0 in r['slots']:
                r['slots'][r['slots'].index(0)] = code
                placed += 1
    return rows


def drop_rows_with_clan(orig, vfs, side_actors, monsters=None):
    """rose_gameplay.drop_rows + the clan quest materials of the zone being built (CLAN_MATERIALS)"""
    rows, stb = orig(vfs, side_actors, monsters)
    items = CLAN_MATERIALS.get(Z.ZONE)
    if items and rows:
        rows = add_materials(rows, items)
    return rows, stb


def install():
    """wraps rose_gameplay.drop_rows once (idempotent)"""
    global _orig
    if _orig is not None:
        return
    _orig = G.drop_rows
    o = _orig

    def drop_rows(vfs, side_actors, monsters=None):
        return drop_rows_with_clan(o, vfs, side_actors, monsters)
    drop_rows.__doc__ = drop_rows_with_clan.__doc__
    G.drop_rows = drop_rows
