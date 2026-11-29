#!/usr/bin/env python3
"""WaW light grid (GfxWorld.lightGrid) -> the CLGR section of the GSV3 map pack (dynamic model lighting).

WaW lights everything without a lightmap (players, weapons, bots, corpses) from the map's light grid: sample points every
32 x 32 x 64 game units (x, y, z), cell index = floor((p + 131072) / step) per axis (checked on mp_dome: 303 / 319 spawn
points sit in a stored cell, 0 / 319 for any other step / offset). The grid is sparse: only cells near surfaces are stored
(mp_dome 9,303 of 5.7 M cells in the bounding box).

GfxLightGrid (T4, 56 B): hasLightRegions, sunPrimaryLightIndex, mins / maxs uint16[3] (cell indices), rowAxis, colAxis,
rowDataStart uint16[maxs[row] - mins[row] + 1] (0xFFFF = empty row, else the row's offset in rawRowData / 4), rawRowData,
entries GfxLightGridEntry[entryCount] {colorsIndex u16, primaryLightIndex u8, needsTrace u8}, colors
GfxLightGridColors[colorCount] {rgb u8[56][3]} (56 directional samples).

Row record in rawRowData (decoded here; every entry of all 23 German MP maps accounted for exactly):
  uint16 colStart, colCount, zStart, zCount; uint32 firstEntry; then runs until colStart + colCount columns are covered:
  uint8 n, uint8 zn: zn == 0 -> skip n empty columns (2 bytes); else uint8 dz (3 bytes) -> n columns, each with the zn cells
  zStart + dz .. + zn - 1, entries in column-major order (column, then z) from firstEntry on.
So every stored column is ONE contiguous z range: the pack keeps exactly that (no resampling, no loss).

primaryLightIndex: 0 = no primary light (shadow), sunPrimaryLightIndex (1) = the sun reaches the point, 255 = mixed (more
than one primary light / a shadow edge), others = a local primary light (spot / omni). The colours hold the light WITHOUT
the primary light (sun cells are only ~25 % brighter than shadow cells: bounce light, not the sun), so the shader adds
sun visibility x sun colour x N.L like the lightmap's sun term. needsTrace (WaW: a bit mask over the 8 cell corners) marks
cells the engine traces per model; here: the sun visibility moves toward 0.5 by the share of set bits.

CLGR (CoD extension, v1; older loaders / worlds skip it: constant model lighting):
  int32 8:  version 1, tiles TW, TH, column base CB (= TW x TH), entry base EB, entries N, texture width TXW (1024), height TXH
  float32 8: low corner of column (0, 0) / z cell 0 in game units (x, y, z), column step x, y, z step (game units: 32, 32, 64),
             ambient gain applied, 0
  then TXW x TXH uint32 (= one RGBA32 texture, texel i = (i % TXW, i / TXW), u32 little-endian = r g b a bytes):
  [0, CB)       tile table, tile (ti, tj) at tj x TW + ti: 0 = no light grid near, else page p + 1 (8 x 8 column records)
  [CB, EB)      pages of 64 column records (row v x 8 + u): 0 = none, else bits 0-19 entry + 1, 20-25 z cell - z cell 0 of the
                column's first stored cell, 26-31 stored cells - 1 (z ranges are <= 40 cells on every MP map)
  [EB, EB + N)  entries RGBA8: rgb = ambient in lightmap units (byte = value x 128; the shaders' overbright x 2 like the
                lightmap), a = sun visibility 0..255
A model's sample = its column (cell x, y of its position) with the z cell clamped into the column's stored range (the floor
cell under a jumping player, the top cell for one below). Empty columns within FILL_RADIUS of a stored one point to the
nearest stored column (a model between the stored samples, on a ledge, still finds light); farther = 0 = no grid light.
The gain makes grid light match the floor's ambient lightmap (calibrate(): secondary x 1.6 / grid colour, ~2.0-2.2 on
mp_dome / mp_hangar, 1.8 - 2.7 over all MP maps, clamped to GAIN_RANGE). Above MAX_BYTES the z step doubles (mp_downfall /
mp_kneedeep: up to 9 z cells per column -> 128 units); every other MP map keeps 64.

Stdlib only; pypy3 / CPython.
"""
import math
import struct

GRID_STEP = (32.0, 32.0, 64.0)
GRID_OFF = 131072.0
CLGR_VERSION = 1
TILE = 8                            # columns per tile side (the tile table points to pages of 8 x 8 column records)
TEX_W = 1024                        # the CLGR payload is one RGBA32 texture of this width (u32 per texel)
MAX_ENTRIES = (1 << 20) - 1
MAX_BYTES = 1280 << 10               # CLGR budget (the pack fit gives the rest to the colour atlas)
FILL_RADIUS = 6                     # columns (x the column step): farther than ~5 m from a stored sample = no grid light
COL_FIRST_BITS = 20
COL_Z_BITS = 6
AMBIENT_GAIN = 2.1                  # grid colour byte / 255 x gain = lightmap units (calibrate(): mp_dome 2.24, mp_hangar 2.03)
GAIN_RANGE = (1.2, 3.0)
PLI_NONE, PLI_MIXED = 0, 255


def _popcount(x):
    return bin(x).count("1")


def decode_rows(raw, row_start, mins, row_axis, col_axis):
    """rawRowData + rowDataStart -> {(cell x, cell y): (z cell of the first stored cell, stored cells, first entry)}."""
    cols = {}
    for ri, o in enumerate(row_start):
        if o == 0xFFFF:
            continue
        a = 4 * o
        cs, cc, zs, _zc, fe = struct.unpack_from("<4HI", raw, a)
        p, col, e, end = a + 12, cs, fe, cs + cc
        while col < end:
            n, zn = raw[p], raw[p + 1]
            if n == 0:
                raise ValueError(f"light grid row {ri}: empty run")
            if zn == 0:                      # n empty columns
                col += n
                p += 2
                continue
            z0 = zs + raw[p + 2]
            p += 3
            for c in range(col, col + n):
                k = [0, 0]
                k[row_axis] = mins[row_axis] + ri
                k[col_axis] = c
                cols[(k[0], k[1])] = (z0, zn, e)
                e += zn
            col += n
    return cols


class LightGrid:
    """Decoded GfxLightGrid: columns {(cx, cy): (z0, zn, first)} in absolute cell indices, entries, colour means."""

    def __init__(self, md):
        import waw_map as wm
        lg = md.g["lightGrid"]
        self.sun_index = lg["sunPrimaryLightIndex"]
        self.mins, self.maxs = list(lg["mins"]), list(lg["maxs"])
        ra, ca = lg["rowAxis"], lg["colAxis"]
        self.row_axis, self.col_axis = ra, ca
        rds = [r[0] for r in md.arr(lg["rowDataStart"], "H")]
        raw = wm.deref(lg["rawRowData"])
        b = bytes(md.u[raw.pos:raw.pos + raw.count]) if raw is not None and getattr(raw, "pos", None) is not None else b""
        self.entries = md.arr(lg["entries"], "HBB")
        cols = md.arr(lg["colors"], "168B")
        self.colors = [tuple(sum(c[k::3]) / 56.0 for k in range(3)) for c in cols]
        self.columns = decode_rows(b, rds, self.mins, ra, ca)
        self.decoded_entries = sum(c[1] for c in self.columns.values())

    # -- per entry light
    def entry_light(self, i, gain=AMBIENT_GAIN):
        """(r, g, b) ambient in lightmap units (1.0 = byte 128 in the pack), sun visibility 0..1."""
        ci, pli, nt = self.entries[i]
        c = self.colors[ci] if ci < len(self.colors) else (0.0, 0.0, 0.0)
        amb = tuple(x / 255.0 * gain for x in c)
        if pli == self.sun_index:
            vis = 1.0
        elif pli == PLI_MIXED:
            vis = 0.5
        else:
            vis = 0.0
        if nt:
            vis += (0.5 - vis) * _popcount(nt) / 8.0
        return amb, vis

    @staticmethod
    def cell_of(p):
        return tuple(int(math.floor((p[k] + GRID_OFF) / GRID_STEP[k])) for k in range(3))

    def lookup(self, p):
        """Entry index of the stored cell at game position p (z clamped into the column), or None."""
        cx, cy, cz = self.cell_of(p)
        col = self.columns.get((cx, cy))
        if col is None:
            return None
        z0, zn, first = col
        return first + min(max(cz - z0, 0), zn - 1)


def calibrate(md, grid, lmset=0, up=16.0, max_verts=200000):
    """Ratio sum(secondary lightmap x 1.6) / sum(grid colour / 255) over world vertices whose point `up` units along the
    normal lies in a stored cell (the gain that makes a model lit by the grid match the floor's ambient lightmap)."""
    import waw_mappack as mp
    (_, pw, ph, _), (sec, sw, sh, _) = mp.lightmap_planes(md, lmset)
    half = sh // 2
    sg = gg = 0.0
    n = 0
    step = max(1, len(md.verts) // max_verts)
    lit = set()
    for s in md.surfaces:
        if s["lightmap"] == lmset:
            lit.update(range(s["firstVertex"], s["firstVertex"] + s["vertexCount"]))
    for vi in range(0, len(md.verts), step):
        if vi not in lit:
            continue
        p, _, lm, _, nrm = md.verts[vi]
        q = (p[0] + nrm[0] * up, p[1] + nrm[1] * up, p[2] + nrm[2] * up)
        cx, cy, cz = grid.cell_of(q)
        col = grid.columns.get((cx, cy))
        if col is None or not (col[0] <= cz < col[0] + col[1]):
            continue
        e = col[2] + cz - col[0]
        c = grid.colors[grid.entries[e][0]]
        x = min(sw - 1, max(0, int(lm[0] * sw)))
        y = min(half - 1, max(0, int(lm[1] * half)))
        ka, kb = 4 * (y * sw + x), 4 * ((half + y) * sw + x)
        sv = sum((sec[ka + bi] + sec[kb + bi]) * 0.5 for bi in (0, 1, 2)) / 3.0 / 255.0 * 1.6
        sg += sv
        gg += sum(c) / 3.0 / 255.0
        n += 1
    return (sg / gg if gg > 0 else 1.0), n


def _nearest_fill(columns, x0, y0, W, H, step, radius):
    """Column (cx, cy) of the stored column nearest to each pack column (None = none within radius pack columns)."""
    out = [None] * (W * H)
    dist = [1e18] * (W * H)
    # seed: each pack column takes a stored column of its block (block centre nearest)
    for (cx, cy), _ in columns.items():
        i, j = (cx - x0) // step, (cy - y0) // step
        if 0 <= i < W and 0 <= j < H:
            mx, my = x0 + i * step + (step - 1) / 2.0, y0 + j * step + (step - 1) / 2.0
            d = (cx - mx) ** 2 + (cy - my) ** 2
            k = j * W + i
            if d < dist[k]:
                dist[k], out[k] = d, (cx, cy)
    seed = [k for k in range(W * H) if out[k] is not None]
    # multi-source BFS in pack columns (Chebyshev rings), up to radius
    frontier = seed
    hops = [0 if out[k] is not None else -1 for k in range(W * H)]
    r = 0
    while frontier and r < radius:
        r += 1
        nxt = []
        for k in frontier:
            i, j = k % W, k // W
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                a, b2 = i + di, j + dj
                if 0 <= a < W and 0 <= b2 < H:
                    kk = b2 * W + a
                    if hops[kk] < 0:
                        hops[kk] = r
                        out[kk] = out[k]
                        nxt.append(kk)
        frontier = nxt
    return out


def coarse_columns(columns, zdiv):
    """Columns with every zdiv z cells merged (the middle stored cell of each coarse cell): {(cx, cy): (coarse z0, [entry])}."""
    out = {}
    for key, (z0, zn, first) in columns.items():
        c0, c1 = z0 // zdiv, (z0 + zn - 1) // zdiv
        es = []
        for c in range(c0, c1 + 1):
            lo, hi = max(z0, c * zdiv), min(z0 + zn - 1, c * zdiv + zdiv - 1)
            es.append(first + (lo + hi) // 2 - z0)
        out[key] = (c0, es)
    return out


def clgr_section(grid, gain=AMBIENT_GAIN, radius=FILL_RADIUS, max_bytes=MAX_BYTES):
    """CLGR bytes + stats (None, stats when the map has no light grid / it does not fit the record bits). Above max_bytes
    the z step doubles (forest maps store up to 9 z cells per column: mp_downfall 1.8 MB at 64 units -> under 1 MB)."""
    if not grid.columns or not grid.entries:
        return None, {"columns": 0}
    xs = [c[0] for c in grid.columns]
    ys = [c[1] for c in grid.columns]
    x0, y0 = min(xs) - radius, min(ys) - radius
    W = max(xs) + radius - x0 + 1
    H = max(ys) + radius - y0 + 1
    TW, TH = (W + TILE - 1) // TILE, (H + TILE - 1) // TILE
    W, H = TW * TILE, TH * TILE
    zmax = 1 << COL_Z_BITS
    near = _nearest_fill(grid.columns, x0, y0, W, H, 1, radius)
    used = sorted(set(k for k in near if k is not None))
    n_pages = len(set(((k // W) // TILE) * TW + (k % W) // TILE for k in range(W * H) if near[k] is not None))
    zdiv = 1
    while True:
        cols = coarse_columns(grid.columns, zdiv)
        n_ent = sum(len(cols[k][1]) for k in used)
        if zdiv >= 8 or 64 + 4 * (TW * TH + 64 * n_pages + n_ent) + 4 * TEX_W <= max_bytes:
            break
        zdiv *= 2
    z_lo = min(c[0] for c in cols.values())
    z_hi = max(c[0] + len(c[1]) for c in cols.values())
    remap, ents = {}, []
    for key in used:
        remap[key] = len(ents)
        for e in cols[key][1]:
            ents.append(grid.entry_light(e, gain))
    if len(ents) >= MAX_ENTRIES:
        return None, {"columns": len(grid.columns), "error": f"{len(ents)} entries > {MAX_ENTRIES}"}
    tiles = [0] * (TW * TH)
    pages = []                                        # 64 column records each
    clamped = 0
    for tj in range(TH):
        for ti in range(TW):
            recs = [0] * (TILE * TILE)
            for v in range(TILE):
                for u in range(TILE):
                    key = near[(tj * TILE + v) * W + ti * TILE + u]
                    if key is None:
                        continue
                    z0, es = cols[key]
                    zn = len(es)
                    dz = z0 - z_lo
                    if dz >= zmax or zn > zmax:
                        clamped += 1
                        dz, zn = min(dz, zmax - 1), min(zn, zmax)
                    recs[v * TILE + u] = (remap[key] + 1) | (dz << COL_FIRST_BITS) | ((zn - 1) << (COL_FIRST_BITS + COL_Z_BITS))
            if any(recs):
                pages.append(recs)
                tiles[tj * TW + ti] = len(pages)      # 1-based page
    col_base = TW * TH
    ent_base = col_base + TILE * TILE * len(pages)
    N = len(ents)
    total = ent_base + N
    TEXH = max(1, (total + TEX_W - 1) // TEX_W)
    buf = bytearray(4 * TEX_W * TEXH)
    struct.pack_into("<%dI" % len(tiles), buf, 0, *tiles)
    for p, recs in enumerate(pages):
        struct.pack_into("<64I", buf, 4 * (col_base + 64 * p), *recs)
    sun_cells = 0
    for i, (amb, vis) in enumerate(ents):
        o = 4 * (ent_base + i)
        for c in range(3):
            buf[o + c] = min(255, int(amb[c] * 128.0 + 0.5))
        buf[o + 3] = min(255, int(vis * 255.0 + 0.5))
        sun_cells += vis > 0.5
    ox = x0 * GRID_STEP[0] - GRID_OFF
    oy = y0 * GRID_STEP[1] - GRID_OFF
    oz = z_lo * zdiv * GRID_STEP[2] - GRID_OFF
    hdr = struct.pack("<8i8f", CLGR_VERSION, TW, TH, col_base, ent_base, N, TEX_W, TEXH,
                      ox, oy, oz, GRID_STEP[0], GRID_STEP[1], GRID_STEP[2] * zdiv, gain, 0.0)
    data = hdr + bytes(buf)
    st = {"columns": len(grid.columns), "tiles": [TW, TH], "pages": len(pages), "filled": sum(1 for k in near if k is not None),
          "entries": N, "grid_entries": len(grid.entries), "z_cells": [z_lo, z_hi], "z_step": GRID_STEP[2] * zdiv, "z_clamped": clamped,
          "sun_entries": sun_cells, "texture": [TEX_W, TEXH], "bytes": len(data), "gain": round(gain, 4)}
    return data, st


def read_clgr(data):
    """Parse CLGR bytes -> dict (offline twin of GsvrPackLoader.ReadCodLight)."""
    hv = struct.unpack_from("<8i8f", data, 0)
    ver, TW, TH, cb, eb, N, TXW, TXH = hv[:8]
    if ver != CLGR_VERSION or len(data) != 64 + 4 * TXW * TXH or eb + N > TXW * TXH or cb != TW * TH:
        raise ValueError("bad CLGR")
    return {"TW": TW, "TH": TH, "col_base": cb, "ent_base": eb, "N": N, "tex": (TXW, TXH), "origin": hv[8:11],
            "step": hv[11:14], "gain": hv[14], "t": data[64:]}


def _u32(g, i):
    return struct.unpack_from("<I", g["t"], 4 * i)[0]


def sample(g, p):
    """The shaders' lookup (GsvrCod.cginc CodGridAt: tile -> page column -> entry; nearest column, z clamped into it): game
    position p -> ((r, g, b) lightmap units, sun visibility) or None (outside the box / no stored column near)."""
    i = int(math.floor((p[0] - g["origin"][0]) / g["step"][0]))
    j = int(math.floor((p[1] - g["origin"][1]) / g["step"][1]))
    if not (0 <= i < g["TW"] * TILE and 0 <= j < g["TH"] * TILE):
        return None
    page = _u32(g, (j // TILE) * g["TW"] + i // TILE)
    if page == 0:
        return None
    v = _u32(g, g["col_base"] + (page - 1) * TILE * TILE + (j % TILE) * TILE + i % TILE)
    if v == 0:
        return None
    first = (v & ((1 << COL_FIRST_BITS) - 1)) - 1
    dz = (v >> COL_FIRST_BITS) & ((1 << COL_Z_BITS) - 1)
    zn = (v >> (COL_FIRST_BITS + COL_Z_BITS)) + 1
    cz = int(math.floor((p[2] - g["origin"][2]) / g["step"][2]))
    o = 4 * (g["ent_base"] + first + min(max(cz - dz, 0), zn - 1))
    r, gg, b, a = g["t"][o:o + 4]
    return (r / 128.0, gg / 128.0, b / 128.0), a / 255.0


def render_top(g, path, z=None, scale=2):
    """Top-down PNG of the packed grid (each column's cell at height z in game units; None = the column's lowest stored cell:
    the floor). Colour = ambient + sun visibility x a warm sun tint (what a soldier standing there gets, roughly), dark blue =
    no grid light. North (+y) up."""
    W, H = g["TW"] * TILE, g["TH"] * TILE
    px = []
    for j in range(H - 1, -1, -1):
        row = []
        for i in range(W):
            x = g["origin"][0] + (i + 0.5) * g["step"][0]
            y = g["origin"][1] + (j + 0.5) * g["step"][1]
            s = sample(g, (x, y, g["origin"][2] - 1e4 if z is None else z))
            if s is None:
                rgb = (0, 0, 40)
            else:
                (r, gg, b), vis = s
                rgb = tuple(min(255, int(255 * (c + vis * t) * 0.5)) for c, t in zip((r, gg, b), (1.0, 0.9, 0.7)))
            row.extend([rgb] * scale)
        for _ in range(scale):
            px.extend(row)
    _write_png(path, W * scale, H * scale, px)


def _write_png(path, w, h, px):
    import zlib
    raw = bytearray()
    for y in range(h):
        raw.append(0)
        for x in range(w):
            raw.extend(px[y * w + x])
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0)) +
                chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))


def main():
    import argparse
    import json
    import os
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import waw_map as wm
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ff")
    ap.add_argument("--out", help="directory for the CLGR dump + previews (scratch)")
    ap.add_argument("--calibrate", action="store_true")
    a = ap.parse_args()
    md = wm.MapData(a.ff, log=lambda *x: None)
    grid = LightGrid(md)
    st = {"entries": len(grid.entries), "decoded": grid.decoded_entries, "columns": len(grid.columns),
          "colors": len(grid.colors), "sun_index": grid.sun_index, "mins": grid.mins, "maxs": grid.maxs}
    if a.calibrate:
        st["calibration"] = calibrate(md, grid)
    data, cst = clgr_section(grid, min(GAIN_RANGE[1], max(GAIN_RANGE[0], st["calibration"][0])) if a.calibrate else AMBIENT_GAIN)
    st["clgr"] = cst
    if a.out and data:
        os.makedirs(a.out, exist_ok=True)
        name = os.path.splitext(os.path.basename(a.ff))[0]
        with open(os.path.join(a.out, name + ".clgr"), "wb") as f:
            f.write(data)
        g = read_clgr(data)
        render_top(g, os.path.join(a.out, name + "_floor.png"))
    print(json.dumps(st, indent=1))


if __name__ == "__main__":
    main()
