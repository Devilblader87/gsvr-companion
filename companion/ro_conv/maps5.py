"""RO classic maps, fifth wave (docs/design/ro_maps5.md, w57 lane "maps5"): the missing Prontera field ring (prt_fild01-03, 06, 07, 09-11) and the pre-renewal Novice
Training Grounds (new_zone01-04, the client-side clone names of rAthena's new_1-1 .. new_1-4).

One table (WORLD) = the lane's 12 maps in world id order: world id = MAPS5_BASE + index (98..109, right after the 11 maps of maps4b 87..97). The world holds up to 256 maps
(w52 mapcap). Every map is an ordinary ro_conv map pack (no new converter code), ON DEMAND (cluster -2, the w39 rule): never fetched in the background, a warp fetches it behind
the loading curtain, resident while the player is on one of them or one warp away, kept under the on-demand RAM budget. Music + fog per map come from the converter (RATM + snd_<map>
for every map of PACKS).

Classic PRE-RENEWAL rAthena (GPL-3.0) numbers only; labels are our own English names.

The ring closes the holes the earlier lanes left around Prontera:
  prontera east      -> prt_fild06 (rAthena prt003), the gate that had no map behind it (Stefan's "no portal east of Prontera").
  prt_fild08 west    -> prt_fild07 (rAthena prtf14-1 / prtf15-1), the road west of the start field (Stefan's "nothing west of prt_fild08").
  the northern ring  prt_fild01, prt_fild02, prt_fild03 join the loaded fields prt_fild00 / prt_fild04 / prt_fild05 and mjolnir_11 through rAthena's own rows; the south-west
                     fields prt_fild09, prt_fild10, prt_fild11 join prt_fild07 / prt_fild08 and the loaded Sograt fields moc_fild01 / moc_fild20.
The Novice Training Grounds use the names the OWNER'S CLIENT has (data\\new_zone01..04.rsw / .gat / .gnd; data\\new_1-1.* does not exist there). rAthena's pre-renewal novice
scripts still say new_1-1 .. new_1-4 (npc/pre-re/jobs/novice/novice.txt, npc/warps/other/jobquests.txt); its changelog 1.6 records the clone rename new_1-? -> new_zone0?,
but the client's clone maps do NOT carry the new_1 layout: the rAthena script / warp cells (100,29; 38,182; 96,21; 99,10) are disconnected there. The training-ground
links are therefore our own walkable edge cells of the client maps (synthetic `bridge#` rows, documented in BRIDGES).
"""
MAPS5_BASE = 98

# (map, label, area, kind)
WORLD = (
    ('prt_fild01', 'Prontera field 01', 'prontera', 'field'),
    ('prt_fild02', 'Prontera field 02', 'prontera', 'field'),
    ('prt_fild03', 'Prontera field 03', 'prontera', 'field'),
    ('prt_fild06', 'Prontera field 06', 'prontera', 'field'),
    ('prt_fild07', 'Prontera field 07', 'prontera', 'field'),
    ('prt_fild09', 'Prontera field 09', 'prontera', 'field'),
    ('prt_fild10', 'Prontera field 10', 'prontera', 'field'),
    ('prt_fild11', 'Prontera field 11', 'prontera', 'field'),
    ('new_zone01', 'Novice Training Grounds 1', 'novice', 'town'),
    ('new_zone02', 'Novice Training Grounds 2', 'novice', 'town'),
    ('new_zone03', 'Novice Training Grounds 3', 'novice', 'town'),
    ('new_zone04', 'Novice Training Grounds 4', 'novice', 'town'),
)
AREAS = ('prontera', 'novice')
NAMES = tuple(r[0] for r in WORLD)
LABEL = dict((r[0], r[1]) for r in WORLD)
AREA = dict((r[0], r[2]) for r in WORLD)
KIND = dict((r[0], r[3]) for r in WORLD)
# loaded maps of earlier lanes this lane's warps touch (read only here): the Prontera fields of the towns lane, the north field, the Mjolnir road of maps4a and the two
# Sograt fields of the towns lane
TOWN_ENDS = ('prontera', 'prt_fild05', 'prt_fild08', 'mjolnir_11', 'moc_fild01', 'moc_fild20')
# maps without rAthena monsters: the three tutorial-only training rooms (new_1-3 has the training mobs); every field of the lane has spawn rows
NO_MOBS = ('new_zone01', 'new_zone02', 'new_zone04')
MOB_MAPS = tuple(n for n in NAMES if n not in NO_MOBS)
# no boss_monster row (MvpExp > 0) exists on any map of this lane (npc/pre-re/mobs/fields/prontera.txt, the training rows of npc/pre-re/jobs/novice/novice.txt): no MVP slot is added
MVPS = ()

# rAthena's pre-renewal novice scripts use new_1-1 .. new_1-4, but the owner's client has only the clone maps new_zone01 .. new_zone04 and their GAT layout is NOT
# the new_1 layout (the script cells 100,29 / 38,182 / 96,21 / 99,10 do not connect there). The training ground therefore uses our own walkable edge cells of the
# client's clone maps (the south / north edge of each map's main walkable component): the rows are synthetic `bridge#` joins like the ferry pairs of maps3.
BRIDGES = (
    ('prontera', 273, 356, 1, 1, 'new_zone01', 120, 33, 'bridge#nov1'),        # into the training ground (the Receptionist's Prontera cell 273,354 as the reference)
    ('new_zone01', 119, 33, 1, 1, 'prontera', 273, 354, 'bridge#nov1r'),       # back out early
    ('new_zone01', 121, 173, 1, 1, 'new_zone02', 95, 68, 'bridge#nov2'),
    ('new_zone02', 95, 68, 1, 1, 'new_zone01', 119, 33, 'bridge#nov2r'),
    ('new_zone02', 97, 123, 1, 1, 'new_zone03', 96, 17, 'bridge#nov3'),
    ('new_zone03', 96, 17, 1, 1, 'new_zone02', 98, 123, 'bridge#nov3r'),
    ('new_zone03', 66, 182, 1, 1, 'new_zone04', 103, 8, 'bridge#nov4'),
    ('new_zone04', 103, 8, 1, 1, 'new_zone03', 65, 182, 'bridge#nov4r'),
    ('new_zone04', 82, 29, 1, 1, 'prontera', 273, 354, 'bridge#nov5'),         # back to Prontera (Hanson's reference cell)
)
# the three chains of the client scenario RO:romaps5 (pure helper GsvrRoTest.LChainArea5): 4 stops, 3 hops each
CHAINS = (('prontera', 'prt_fild06', 'prt_fild02', 'prt_fild01'),
          ('prt_fild08', 'prt_fild07', 'prt_fild09', 'prt_fild10'),
          ('new_zone01', 'new_zone02', 'new_zone03', 'new_zone04'))
ONDEMAND_BUDGET_MB = 150          # GsvrRoMaps.onDemandBudgetMB: unchanged by this lane

from .maps5_data import LINKS, MEASURED   # noqa: E402  GENERATED by tools/ro_maps5_gen.py: links per map, (terrain blocks, object chunks, LZoneMB x10) of the converted packs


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
    return MAPS5_BASE + NAMES.index(name)
