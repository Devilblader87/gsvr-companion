"""RO warp-table capacity: the single source of the limits and an exact Python port of LParseWarps.

The tests must not repeat the old literals (512 / 768). They read `GsvrRoMaps.MaxWarps` from the C#
source and compare the committed row count with it. `parse_warps` mirrors `GsvrRoMaps.LParseWarps`
(including its documented truncation: at most `max_rows` rows are stored, a longer table stops at the
limit and returns the stored count; a row that would overrun `out_w` is not written).

The RO map-id capacity is split over `ro_conv.towns.MAX_MAPS` (the last world id), `GsvrRoMaps.MaxMaps`
(one more: id MaxMaps - 1 is the reserved lobby word) and `MaskWords` (the int[] masks must hold every
id, lobby included). `max_maps` / `mask_words` read the C# values; `check_map_cap` is the cross-layer
invariant the tests (and their mutation control) use.

  cd companion && python3 -I test_ro_maps4a.py
  cd companion && python3 -I test_ro_mapcap.py
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOURCE = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Scripts', 'GsvrRoMaps.cs')
EDITOR = os.path.join(ROOT, 'unity', 'Assets', 'GoldSrcVR', 'Editor')

# every warp file the scene builder appends to maps.warpData, in builder order
WARP_FILES = ('ro_warps.txt', 'ro_culvert_warps.txt', 'ro_dungeon_warps.txt', 'ro_jobmap_warps.txt',
              'ro_maps2_warps.txt', 'ro_maps3_warps.txt', 'ro_maps4a_warps.txt', 'ro_maps4b_warps.txt',
              'ro_maps5_warps.txt')

# GsvrRoMaps: WStride, WMap (the record layout stays untouched)
WSTRIDE = 8
WMAP = 0

# GsvrRoMaps: the map-id capacity (one declaration: "MaxMaps = 256, MaskWords = 8;")
_MAXWARPS = re.compile(r'\bMaxWarps\s*=\s*(\d+)\s*;')
_MAXMAPS = re.compile(r'\bMaxMaps\s*=\s*(\d+)\s*[,;]')
_MASKWORDS = re.compile(r'\bMaskWords\s*=\s*(\d+)\s*[,;]')


def read_text(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


def _const(pattern, name, path):
    m = pattern.search(read_text(path))
    if not m:
        raise AssertionError('GsvrRoMaps.%s not found in %s' % (name, path))
    return int(m.group(1))


def max_warps(path=SOURCE):
    """GsvrRoMaps.MaxWarps as an int (fails loudly when the constant is missing or renamed)."""
    return _const(_MAXWARPS, 'MaxWarps', path)


def max_maps(path=SOURCE):
    """GsvrRoMaps.MaxMaps as an int (world ids 0 .. MaxMaps - 2; id MaxMaps - 1 = the lobby word)."""
    return _const(_MAXMAPS, 'MaxMaps', path)


def mask_words(path=SOURCE):
    """GsvrRoMaps.MaskWords as an int (each word holds 32 map ids)."""
    return _const(_MASKWORDS, 'MaskWords', path)


def map_cap_failures(town_max, max_maps, mask_words):
    """Every way the split RO map-id capacity can drift apart ([] = the layers agree).

    town_max = ro_conv.towns.MAX_MAPS (the highest WORLD id), max_maps = GsvrRoMaps.MaxMaps
    (one above it: id MaxMaps - 1 is the reserved lobby word), mask_words = GsvrRoMaps.MaskWords.
    """
    fails = []
    if town_max + 1 != max_maps:
        fails.append('towns.MAX_MAPS %d + 1 != GsvrRoMaps.MaxMaps %d (id MaxMaps - 1 must stay the reserved lobby word)'
                     % (town_max, max_maps))
    bits = mask_words * 32
    if bits < max_maps:
        fails.append('GsvrRoMaps.MaxMaps %d does not fit MaskWords %d * 32 = %d bits'
                     % (max_maps, mask_words, bits))
    if not max_maps - 1 < bits:
        fails.append('map id MaxMaps - 1 = %d does not fit MaskWords %d * 32 = %d bits'
                     % (max_maps - 1, mask_words, bits))
    return fails


def check_map_cap(town_max, max_maps, mask_words):
    """The cross-layer RO map-id capacity invariant: raises AssertionError naming every broken pair."""
    fails = map_cap_failures(town_max, max_maps, mask_words)
    if fails:
        raise AssertionError('RO map-id capacity layers disagree: ' + '; '.join(fails))


def data_lines(text):
    """The warp rows the table parser sees: no blank lines, no '#' comments."""
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]


def committed_rows(editor=EDITOR, files=WARP_FILES):
    """Rows in the committed warp files (all of them are valid rows, see the suites)."""
    return sum(len(data_lines(read_text(os.path.join(editor, f)))) for f in files)


def parse_warps(text, names, max_rows, out_w=None):
    """Exact port of GsvrRoMaps.LParseWarps; returns (stored rows, out_w, out_name)."""
    if out_w is None:
        out_w = [0] * (max_rows * WSTRIDE)
    out_name = [''] * max_rows
    n = 0
    for ln in text.split('\n'):
        if n >= max_rows:
            break
        ln = ln.strip()
        if not ln or ln[0] == '#':
            continue
        f = [x for x in re.split(r'[ \t]+', ln) if x]
        if len(f) < 8:
            continue
        if f[0] not in names or f[5] not in names:
            continue
        try:
            x, y, sx, sy, tx, ty = (int(v) for v in (f[1], f[2], f[3], f[4], f[6], f[7]))
        except ValueError:
            continue
        if sx < 0 or sy < 0:
            continue
        b = n * WSTRIDE
        if b + WSTRIDE > len(out_w):
            break
        m, t = names.index(f[0]), names.index(f[5])
        out_w[b:b + WSTRIDE] = [m, x, y, sx, sy, t, tx, ty]
        if n < len(out_name):
            out_name[n] = f[8] if len(f) > 8 else ''
        n += 1
    return n, out_w, out_name
