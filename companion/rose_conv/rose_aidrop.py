"""ROSE w46 CONTENT (companion-owned, like rose_npcskills.py: the vendored converter files stay byte-identical to rose-vrchat): the item list of the monsters' AI action
"drop random item" (AIP action 18) in the AIPS records.

The vendored rose_aips.norm_act keeps action 18 as an empty record (op 18, all values 0), so the runtime could not drop anything: the bosses' and field monsters' script drops
(boss loot on death, potions / materials while they are hit, the clan bosses' death chests) never appeared. rose-offline (rose-file-readers aip.rs action 18, npc_ai_system.rs
ai_action_drop_random_item): five u16 base-1000 item numbers (type x 1000 + number); the server picks ONE of the five at random, an entry that is no item (0) drops nothing, the
item is a plain base item (quantity 1, no owner, no rolled stats) at the monster's position.

Normalised record (GsvrRoseAi.Act op 18 / DropCode): (18, 0, 0, 0, i0 | i1 << 16, i2 | i3 << 16, i4). Item numbers above 0x7FFF are no ROSE item (types end at 14) and become 0,
so v0 / v1 stay positive int32. A pack built before w46 has the empty record: every slot reads 0, nothing drops (the old behaviour).

`install()` wraps rose_aips.norm_act once (idempotent); rose_aips.program looks the name up at call time. No number or text of the game is committed: every item id is read from
the player's own client at conversion time.
"""
import struct

import rose_aips

OP_DROP = 18
SLOTS = 5
ITEM_MAX = 0x7FFF
_U5 = struct.Struct('<5H')

_orig = None


def drop_items(pl):
    """AIP action 18 payload -> the five item numbers (0 = no item; short payload / non-item numbers -> 0)"""
    if len(pl) < _U5.size:
        return (0,) * SLOTS
    return tuple(v if 0 < v <= ITEM_MAX else 0 for v in _U5.unpack_from(pl, 0))


def norm_drop(pl):
    """payload -> the normalised record (18, 0, 0, 0, v0, v1, v2)"""
    i = drop_items(pl)
    return (OP_DROP, 0, 0, 0, i[0] | (i[1] << 16), i[2] | (i[3] << 16), i[4])


def unpack(rec):
    """normalised record -> the five item numbers (the runtime's GsvrRoseAi.DropCode, for tests)"""
    v0, v1, v2 = rec[4], rec[5], rec[6]
    return (v0 & 0xFFFF, (v0 >> 16) & 0xFFFF, v1 & 0xFFFF, (v1 >> 16) & 0xFFFF, v2 & 0xFFFF)


def install():
    global _orig
    if _orig is not None:
        return
    _orig = rose_aips.norm_act
    orig = _orig

    def norm_act(op, pl):
        if op == OP_DROP:
            return norm_drop(pl)
        return orig(op, pl)
    rose_aips.norm_act = norm_act
