"""RO classic maps, fourth wave part A (docs/design/ro_maps4a.md, w54 lane "maps4a"): Al De Baran + its interiors (Kafra Headquarters), the Mt. Mjolnir fields 11 + 12 (the road to the town), the Clock Tower
(c_tower1-4) and the Clock Tower basement (alde_dun01-04): levels 40 - 70.

One table (WORLD) = the lane's 12 maps in world id order: world id = MAPS4A_BASE + index (75..86, right after the 13 maps of the w53 wave). The lane RESERVES ids 75..86; the lane maps4b (Sphinx + Pyramid 2-4)
follows contiguously (MAPS4B_BASE 87, w55 integration: the old 16-id gap plan is dropped). The world holds up to 256 maps (w52 mapcap).
Every map is an ordinary ro_conv map pack (no new converter code), ON DEMAND (cluster -2, the w39 rule): never fetched in the background, a warp fetches it behind the loading curtain, resident while the player
is on one of them or one warp away, kept under the on-demand RAM budget. Music + fog per map come from the converter (RATM + snd_<map> for every map of PACKS).

Classic PRE-RENEWAL rAthena (GPL-3.0) numbers only; labels are our own English names.

How the player gets there (rAthena: prt_fild02 -> mjolnir_11 -> mjolnir_10 -> mjolnir_05 -> mjolnir_12 -> aldebaran; mjolnir_10 / 05 are not world maps; prt_fild02 is loaded by the w57 maps5 lane):
  bridge#ald1    prt_fild05 (loaded) -> mjolnir_11: one-way shortcut over the still-unloaded mjolnir_09 (rAthena prtf013 span, arrival prtf012's cell). Since w57 the real mjol010 row in
                 ro_maps5_warps.txt owns mjolnir_11 174,20 -> prt_fild02; bridge#ald2 is gone.
  bridge#ald3/4  mjolnir_11 <-> mjolnir_12: stands in for the walk over mjolnir_10 + mjolnir_05 (rAthena mjol16-1 / mjol08-1 cells, arrivals of mjol16 / mjol08).
  mjol012 / ald001  mjolnir_12 <-> aldebaran are the REAL rAthena warps.
  c_tower4 + alde_dun04 (KEY_MAPS): entered only through the key-gated Gatekeeper NPCs in rAthena; no row leads in here (QA jump only), the ways out are the real rows.
  The random trap warps of the Clock Tower and its basement (rAthena `script` NPCs ald008r, ald014r, clt006r .. clt031r: a touch picks one of several cells) are not warp-table rows; they stay out (documented gap).
"""
MAPS4A_BASE = 75
MAPS4B_BASE = 87           # the next lane (maps4b: Sphinx + Pyramid 2-4) starts here, contiguous (w55 integration)

# (map, label, area, kind)
WORLD = (
    ('aldebaran', 'Al De Baran', 'aldebaran', 'town'),
    ('aldeba_in', 'Al De Baran interiors', 'aldebaran', 'town'),
    ('mjolnir_11', 'Mt. Mjolnir 11', 'mjolnir', 'field'),
    ('mjolnir_12', 'Mt. Mjolnir 12', 'mjolnir', 'field'),
    ('c_tower1', 'Clock Tower 1F', 'clocktower', 'dungeon'),
    ('c_tower2', 'Clock Tower 2F', 'clocktower', 'dungeon'),
    ('c_tower3', 'Clock Tower 3F', 'clocktower', 'dungeon'),
    ('c_tower4', 'Clock Tower 4F', 'clocktower', 'dungeon'),
    ('alde_dun01', 'Clock Tower B1', 'clocktower', 'dungeon'),
    ('alde_dun02', 'Clock Tower B2', 'clocktower', 'dungeon'),
    ('alde_dun03', 'Clock Tower B3', 'clocktower', 'dungeon'),
    ('alde_dun04', 'Clock Tower B4', 'clocktower', 'dungeon'),
)
AREAS = ('aldebaran', 'mjolnir', 'clocktower')
NAMES = tuple(r[0] for r in WORLD)
LABEL = dict((r[0], r[1]) for r in WORLD)
AREA = dict((r[0], r[2]) for r in WORLD)
KIND = dict((r[0], r[3]) for r in WORLD)
# loaded maps of earlier lanes this lane's bridges / Kafra teleports touch (read only here)
TOWN_ENDS = ('prt_fild05', 'geffen', 'izlude')
# maps without rAthena monsters (the town and its interiors; the Clock Tower and the fields all have spawn rows)
NO_MOBS = ('aldebaran', 'aldeba_in')
# no boss_monster row (MvpExp > 0) exists on any map of this lane (npc/pre-re/mobs/dungeons/{c_tower,alde_dun}.txt, fields/mjolnir.txt rows of mjolnir_11 / 12): no MVP slot is added
MVPS = ()
# no regular road leads into c_tower4 / alde_dun04 (rAthena: the Gatekeeper Boy NPCs on c_tower3 10,249 / alde_dun03 264,16 warp a player who hands in the Key of the Clock Tower 7026 / Underground Key 7027): like
# the w53 event map gef_dun03 both maps are registered (monsters, ways out) but no warp row leads in; the key trade is an NPC lane's work
KEY_MAPS = ('c_tower4', 'alde_dun04')

# synthetic joins (module doc): (map, x, y, sx, sy, target, tx, ty, name); cells are rAthena's own cells (walkable), arrivals lie outside every span (tools/ro_maps4a_gen.py check)
# w57 maps5: bridge#ald2 is gone - prt_fild02 is loaded now, so the real rAthena row mjol010 (mjolnir_11 174,20 -> prt_fild02 173,379) owns that span; bridge#ald1
# (prt_fild05 -> mjolnir_11) stays one-way as the shortcut over the still-unloaded mjolnir_09 (the way back is mjolnir_11 -> prt_fild02 -> prt_fild06 -> prontera -> prt_fild05).
BRIDGES = (
    ('prt_fild05', 105, 381, 5, 2, 'mjolnir_11', 174, 23, 'bridge#ald1'),       # rAthena prtf013 (prt_fild05 -> mjolnir_09) span, arrival = prtf012's cell on mjolnir_11 (the road from prt_fild02)
    ('mjolnir_11', 20, 220, 2, 4, 'mjolnir_12', 220, 29, 'bridge#ald3'),        # rAthena mjol16-1 span (towards mjolnir_10); arrival = mjol08's cell on mjolnir_12 (the road over mjolnir_05)
    ('mjolnir_12', 220, 26, 3, 2, 'mjolnir_11', 23, 220, 'bridge#ald4'),        # rAthena mjol08-1 span; arrival = mjol16's cell on mjolnir_11
)
# the three chains of the client scenario RO:romaps4a (GsvrRoTest.LChainArea4a): 4 stops, 3 hops each
CHAINS = (('prt_fild05', 'mjolnir_11', 'mjolnir_12', 'aldebaran'),
          ('aldebaran', 'c_tower1', 'alde_dun01', 'c_tower2'),
          ('aldebaran', 'aldeba_in', 'aldebaran', 'mjolnir_12'))
ONDEMAND_BUDGET_MB = 150          # GsvrRoMaps.onDemandBudgetMB: unchanged by this lane. GsvrRoMaps.Evict() only takes NON-resident on-demand maps, so a resident set may exceed it (documented in the builder):
# two sets of this lane do - the Clock Tower 3F hub (c_tower3 + 1F + 2F + B1 + B2 + B3 = 142.2 MB) and B3 (c_tower1 + 2 + 3 + alde_dun02 + 03 = 127.6 MB). RESIDENT_CAP_MB is the hard ceiling the tests pin;
# an integrator that wants the budget to cover them raises RoOnDemandBudgetMB to 150 (builder + this constant + the maps2 / maps3 pins).
RESIDENT_CAP_MB = 150
OVER_BUDGET = ()

from .maps4a_data import LINKS, MEASURED, NPC_GROUPS, NPC_SET_IDS   # noqa: E402  GENERATED by tools/ro_maps4a_gen.py: links per map, pack numbers, the npc_aldebaran sprite pack


def resident(cur, names=NAMES):
    """the lane maps kept loaded while the player is on `cur`: `cur` itself + every lane map one warp away from it (the w39 rule == GsvrRoMaps.LResident for on-demand maps)"""
    out = []
    if cur not in names:
        return out
    for m in names:
        if m == cur or m in LINKS.get(cur, ()):
            out.append(m)
    return out


def world_id(name):
    return MAPS4A_BASE + NAMES.index(name)
